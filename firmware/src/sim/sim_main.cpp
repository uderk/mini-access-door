// Stage A device simulator: runs the door logic on the PC and serves it over
// Modbus TCP. Everything device-specific lives in lib/door_core; this file only
// adds the "transport": sockets, MBAP framing, a real clock and console output.
//
// Usage: program [--port 5020] [--host 127.0.0.1] [--quiet]

#include <chrono>
#include <csignal>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

#ifdef _WIN32
#include <winsock2.h>
#include <ws2tcpip.h>
using socket_t = SOCKET;
static void closeSocket(socket_t sock) { closesocket(sock); }
#else
#include <arpa/inet.h>
#include <netinet/in.h>
#include <sys/select.h>
#include <sys/socket.h>
#include <unistd.h>
using socket_t = int;
static const socket_t INVALID_SOCKET = -1;
static void closeSocket(socket_t sock) { close(sock); }
#endif

#include "DoorController.h"
#include "DoorModbusMap.h"
#include "ModbusPdu.h"

namespace {

volatile std::sig_atomic_t gStop = 0;
void onSignal(int) { gStop = 1; }

const auto kStart = std::chrono::steady_clock::now();
uint32_t nowMs() {
  return static_cast<uint32_t>(std::chrono::duration_cast<std::chrono::milliseconds>(
                                   std::chrono::steady_clock::now() - kStart)
                                   .count());
}

const char* eventName(door::EventCode code) {
  using door::EventCode;
  switch (code) {
    case EventCode::PowerUp: return "POWER_UP";
    case EventCode::AccessGranted: return "ACCESS_GRANTED";
    case EventCode::AccessDenied: return "ACCESS_DENIED";
    case EventCode::LockoutStarted: return "LOCKOUT_STARTED";
    case EventCode::LockoutEnded: return "LOCKOUT_ENDED";
    case EventCode::DeniedLockedOut: return "DENIED_LOCKED_OUT";
    case EventCode::RemoteUnlock: return "REMOTE_UNLOCK";
    case EventCode::Relocked: return "RELOCKED";
    case EventCode::DoorOpened: return "DOOR_OPENED";
    case EventCode::DoorClosed: return "DOOR_CLOSED";
    case EventCode::DoorForcedOpen: return "DOOR_FORCED_OPEN";
    case EventCode::DoorHeldOpen: return "DOOR_HELD_OPEN";
    case EventCode::ConfigChanged: return "CONFIG_CHANGED";
    default: return "UNKNOWN";
  }
}

// Prints what an event's data field means, in words.
void printEventData(const door::Event& event) {
  using door::EventCode;
  static const char* const kConfigNames[door::kConfigFieldCount] = {
      "unlock_time_s", "lockout_threshold", "lockout_time_s", "held_open_time_s"};
  if (event.data == door::kNoData) return;
  if (event.code == EventCode::AccessGranted) {
    std::printf(" user slot %u", static_cast<unsigned>(event.data));
  } else if (event.code == EventCode::ConfigChanged && event.data >= 0x100) {
    std::printf(" PIN slot %u", static_cast<unsigned>(event.data - 0x100));
  } else if (event.code == EventCode::ConfigChanged && event.data < door::kConfigFieldCount) {
    std::printf(" %s", kConfigNames[event.data]);
  } else {
    std::printf(" data=%u", static_cast<unsigned>(event.data));
  }
}

// Prints events that appeared since the last call.
void printNewEvents(const door::DoorController& door, uint16_t& lastPrinted) {
  while (lastPrinted != door.eventSeq()) {
    uint16_t next = static_cast<uint16_t>(lastPrinted + 1);
    // cppcheck thinks next > 0 here, but 65535 + 1 wraps to 0 in the cast; seq 0 is never used.
    // cppcheck-suppress knownConditionTrueFalse
    if (next == 0) next = 1;
    const door::Event event = door.eventSlot(static_cast<uint8_t>(next % door::kEventWindow));
    if (event.seq != next) {
      // Overwritten before we printed it: the console fell behind. Skip ahead.
      std::printf("  ... events up to #%u lost from the window\n", static_cast<unsigned>(next));
    } else {
      std::printf("[%9.3f s] #%-5u %-18s", nowMs() / 1000.0, static_cast<unsigned>(event.seq),
                  eventName(event.code));
      printEventData(event);
      std::printf("\n");
    }
    lastPrinted = next;
  }
  std::fflush(stdout);
}

struct Client {
  socket_t sock;
  std::vector<uint8_t> buffer;
};

// Handles all complete MBAP frames in the client's buffer.
// Returns false if the connection must be closed (protocol violation).
bool serveFrames(Client& client, door::DoorModbusMap& map) {
  // MBAP header: transaction id (2), protocol id (2, must be 0),
  //              length (2, = unit id + PDU), unit id (1)
  while (client.buffer.size() >= 7) {
    const uint8_t* header = client.buffer.data();
    const uint16_t protocolId = static_cast<uint16_t>((header[2] << 8) | header[3]);
    const uint16_t length = static_cast<uint16_t>((header[4] << 8) | header[5]);
    if (protocolId != 0 || length < 2 || length > 1 + modbus::kMaxPduSize) return false;

    const size_t frameSize = 6u + length;
    if (client.buffer.size() < frameSize) return true;  // wait for the rest

    uint8_t response[7 + modbus::kMaxPduSize];
    map.setNow(nowMs());
    const size_t pduLength = modbus::processPdu(map, header + 7, length - 1u, response + 7);
    if (pduLength > 0) {
      response[0] = header[0];  // same transaction id
      response[1] = header[1];
      response[2] = 0;
      response[3] = 0;
      response[4] = static_cast<uint8_t>((pduLength + 1) >> 8);
      response[5] = static_cast<uint8_t>((pduLength + 1) & 0xFF);
      response[6] = header[6];  // same unit id
      send(client.sock, reinterpret_cast<const char*>(response), static_cast<int>(7 + pduLength), 0);
    }
    client.buffer.erase(client.buffer.begin(), client.buffer.begin() + frameSize);
  }
  return true;
}

}  // namespace

int main(int argc, char** argv) {
  int port = 5020;
  std::string host = "127.0.0.1";
  bool quiet = false;
  for (int i = 1; i < argc; ++i) {
    const std::string arg = argv[i];
    if (arg == "--port" && i + 1 < argc) port = std::atoi(argv[++i]);
    else if (arg == "--host" && i + 1 < argc) host = argv[++i];
    else if (arg == "--quiet") quiet = true;
    else {
      std::fprintf(stderr, "usage: %s [--port 5020] [--host 127.0.0.1] [--quiet]\n", argv[0]);
      return 2;
    }
  }

#ifdef _WIN32
  WSADATA wsa;
  if (WSAStartup(MAKEWORD(2, 2), &wsa) != 0) {
    std::fprintf(stderr, "WSAStartup failed\n");
    return 1;
  }
#endif
  std::signal(SIGINT, onSignal);
  std::signal(SIGTERM, onSignal);

  socket_t listener = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
  if (listener == INVALID_SOCKET) {
    std::fprintf(stderr, "socket() failed\n");
    return 1;
  }
  int yes = 1;
  setsockopt(listener, SOL_SOCKET, SO_REUSEADDR, reinterpret_cast<const char*>(&yes), sizeof(yes));

  sockaddr_in address{};
  address.sin_family = AF_INET;
  address.sin_port = htons(static_cast<uint16_t>(port));
  if (inet_pton(AF_INET, host.c_str(), &address.sin_addr) != 1) {
    std::fprintf(stderr, "invalid host: %s\n", host.c_str());
    return 1;
  }
  if (bind(listener, reinterpret_cast<sockaddr*>(&address), sizeof(address)) != 0 ||
      listen(listener, 4) != 0) {
    std::fprintf(stderr, "cannot listen on %s:%d\n", host.c_str(), port);
    return 1;
  }

  door::DoorController controller(nowMs());
  door::DoorModbusMap map(controller, /*simHooks=*/true);
  uint16_t lastPrinted = 0;

  std::printf("Mini access door simulator listening on %s:%d (Modbus TCP)\n", host.c_str(), port);
  if (!quiet) printNewEvents(controller, lastPrinted);
  std::fflush(stdout);

  std::vector<Client> clients;
  const size_t kMaxClients = 8;

  while (!gStop) {
    fd_set readSet;
    FD_ZERO(&readSet);
    FD_SET(listener, &readSet);
    socket_t maxFd = listener;
    for (const Client& client : clients) {
      FD_SET(client.sock, &readSet);
      if (client.sock > maxFd) maxFd = client.sock;
    }

    timeval timeout{0, 10 * 1000};  // 10 ms: also the tick rate of the device logic
    const int ready = select(static_cast<int>(maxFd + 1), &readSet, nullptr, nullptr, &timeout);

    if (ready > 0 && FD_ISSET(listener, &readSet)) {
      socket_t clientSocket = accept(listener, nullptr, nullptr);
      if (clientSocket != INVALID_SOCKET) {
        if (clients.size() >= kMaxClients) closeSocket(clientSocket);
        else clients.push_back(Client{clientSocket, {}});
      }
    }

    for (size_t i = 0; i < clients.size();) {
      Client& client = clients[i];
      bool keep = true;
      if (ready > 0 && FD_ISSET(client.sock, &readSet)) {
        char chunk[512];
        const int received = recv(client.sock, chunk, sizeof(chunk), 0);
        if (received <= 0) {
          keep = false;
        } else {
          client.buffer.insert(client.buffer.end(), chunk, chunk + received);
          keep = serveFrames(client, map);
        }
      }
      if (keep) {
        ++i;
      } else {
        closeSocket(client.sock);
        clients.erase(clients.begin() + static_cast<long>(i));
      }
    }

    controller.tick(nowMs());
    if (!quiet) printNewEvents(controller, lastPrinted);
  }

  for (const Client& c : clients) closeSocket(c.sock);
  closeSocket(listener);
#ifdef _WIN32
  WSACleanup();
#endif
  std::printf("Simulator stopped.\n");
  return 0;
}
