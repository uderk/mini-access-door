"""DoorClient's framing option, without a device: creating a client doesn't connect."""

import pytest
import serial

from door_master import DoorClient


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
    assert opened["baudrate"] == 9600
