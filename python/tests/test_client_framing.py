"""DoorClient's framing option, without a device: creating a client doesn't connect."""

import pytest
import serial
from pymodbus.client import ModbusSerialClient

from door_master import DoorClient
from door_master.client import SERIAL_BAUD_RATE, SERIAL_RETRIES, SERIAL_TIMEOUT_S, TCP_RETRIES, TCP_TIMEOUT_S


def test_client_remembers_where_the_device_is_and_how_it_talks():
    """A new client knows the device's address and its framing"""
    client = DoorClient("192.0.2.1", 1502, framing="rtu")

    assert (client.host, client.port, client.framing) == ("192.0.2.1", 1502, "rtu")


def test_client_uses_modbus_tcp_by_default():
    """Without a framing, the client uses Modbus TCP"""
    assert DoorClient().framing == "tcp"


def test_unknown_framing_is_refused():
    """A framing other than TCP or RTU is refused with a clear error"""
    with pytest.raises(ValueError, match="framing must be 'tcp' or 'rtu'"):
        DoorClient(framing="ascii")


def test_serial_client_talks_rtu_on_the_given_port():
    """A client for a serial port, like Wokwi's, always talks Modbus RTU on that port"""
    client = DoorClient(serial_url="rfc2217://localhost:4000")  # creating it doesn't open the port

    assert (client.host, client.port, client.framing) == ("rfc2217://localhost:4000", None, "rtu")


def test_wokwi_serial_port_opens_without_write_timeout(monkeypatch):
    """Wokwi's serial port is opened without the write timeout its driver doesn't support"""
    opened = {}

    class FakePort:
        inter_byte_timeout = None

        def close(self):
            pass

    def fake_serial_for_url(url, **options):
        opened.update(options, url=url)
        return FakePort()

    monkeypatch.setattr(serial, "serial_for_url", fake_serial_for_url)
    client = DoorClient(serial_url="rfc2217://localhost:4000")

    assert client.connect()
    assert opened["url"] == "rfc2217://localhost:4000"
    assert "write_timeout" not in opened  # pyserial's rfc2217 driver raises NotImplementedError for it
    assert opened["baudrate"] == SERIAL_BAUD_RATE  # test_register_map_sync.py checks it against the firmware


def test_real_serial_port_is_opened_by_pymodbus_itself(monkeypatch):
    """A real serial port like COM3 is opened the normal pymodbus way"""
    calls = []
    monkeypatch.setattr(ModbusSerialClient, "connect", lambda self: calls.append(self.comm_params.host) or True)
    monkeypatch.setattr(serial, "serial_for_url", lambda *args, **kwargs: pytest.fail("our own opening code ran"))

    assert DoorClient(serial_url="COM3").connect()
    assert calls == ["COM3"]


def test_wokwi_serial_port_that_cannot_be_opened_reports_failure(monkeypatch):
    """When Wokwi's serial port can't be opened, connecting says so instead of crashing"""

    def refuse(url, **options):
        raise serial.SerialException("could not open port")

    monkeypatch.setattr(serial, "serial_for_url", refuse)

    assert not DoorClient(serial_url="rfc2217://localhost:4000").connect()


def test_serial_client_waits_less_for_a_reply_than_a_tcp_client():
    """Over a serial port the client gives up on a reply sooner, so a lost request costs less time"""
    assert DoorClient().timeout == TCP_TIMEOUT_S
    assert DoorClient(serial_url="rfc2217://localhost:4000").timeout == SERIAL_TIMEOUT_S
    assert SERIAL_TIMEOUT_S < TCP_TIMEOUT_S
    assert DoorClient(serial_url="COM3", timeout=1.5).timeout == 1.5  # an explicit timeout still wins


def test_serial_client_retries_more_often():
    """Over a serial port a lost request is tried again more often, within the time of one TCP timeout"""
    # DoorClient.retries reads the value back from pymodbus, so this checks what pymodbus really got.
    assert DoorClient().retries == TCP_RETRIES
    assert DoorClient(serial_url="rfc2217://localhost:4000").retries == SERIAL_RETRIES
    assert (SERIAL_RETRIES + 1) * SERIAL_TIMEOUT_S <= TCP_TIMEOUT_S  # the worst case costs no more time
