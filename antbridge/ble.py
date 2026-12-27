"""BlueZ D-Bus GATT server; the system Bluetooth daemon owns the radio."""
import asyncio
import logging

from dbus_fast import BusType, PropertyAccess, Variant, DBusError
from dbus_fast.aio import MessageBus
from dbus_fast.service import ServiceInterface, dbus_property
try:
    from dbus_fast.service import method
except ImportError:
    from dbus_fast.service import dbus_method as method

from .protocol import power_packet

LOG = logging.getLogger(__name__)
ROOT = "/org/antbridge"
SERVICE = ROOT + "/service0"
ADV = "/org/antbridge_advertisement"
GATT = "org.bluez.GattService1"
CHAR = "org.bluez.GattCharacteristic1"
AD = "org.bluez.LEAdvertisement1"


def uuid(short):
    return f"0000{short}-0000-1000-8000-00805f9b34fb"


class PowerService(ServiceInterface):
    def __init__(self):
        super().__init__(GATT)

    @dbus_property(access=PropertyAccess.READ)
    def UUID(self) -> "s":
        return uuid("1818")

    @dbus_property(access=PropertyAccess.READ)
    def Primary(self) -> "b":
        return True


class Characteristic(ServiceInterface):
    def __init__(self, short_uuid, flags, initial_value=b""):
        super().__init__(CHAR)
        self.short_uuid = short_uuid
        self._flags = flags
        self._value = initial_value
        self._notifying = False

    @dbus_property(access=PropertyAccess.READ)
    def UUID(self) -> "s":
        return uuid(self.short_uuid)

    @dbus_property(access=PropertyAccess.READ)
    def Service(self) -> "o":
        return SERVICE

    @dbus_property(access=PropertyAccess.READ)
    def Flags(self) -> "as":
        return self._flags

    @dbus_property(access=PropertyAccess.READ)
    def Value(self) -> "ay":
        return self._value

    @dbus_property(access=PropertyAccess.READ)
    def Notifying(self) -> "b":
        return self._notifying

    @method()
    def ReadValue(self, options: "a{sv}") -> "ay":
        if "read" not in self._flags:
            raise DBusError("org.bluez.Error.NotPermitted", "Not readable")
        offset = options["offset"].value if "offset" in options else 0
        if offset > len(self._value):
            raise DBusError("org.bluez.Error.InvalidOffset", "Invalid offset")
        return self._value[offset:]

    @method()
    def StartNotify(self):
        if "notify" not in self._flags:
            raise DBusError("org.bluez.Error.NotSupported", "Not notifiable")
        if not self._notifying:
            self._notifying = True
            self.emit_properties_changed({"Notifying": True})
            LOG.info("BLE client subscribed to cycling power")

    @method()
    def StopNotify(self):
        if not self._notifying:
            return
        self._notifying = False
        self.emit_properties_changed({"Notifying": False})
        LOG.info("BLE client unsubscribed")

    def publish(self, watts, wheel=None, crank=None):
        self._value = power_packet(watts, wheel, crank)
        if self._notifying:
            # Emit even if watts are unchanged: these are fresh samples.
            self.emit_properties_changed({"Value": self._value})


class Advertisement(ServiceInterface):
    def __init__(self, name):
        super().__init__(AD)
        self.local_name = name
        self.released = asyncio.Event()

    @dbus_property(access=PropertyAccess.READ)
    def Type(self) -> "s":
        return "peripheral"

    @dbus_property(access=PropertyAccess.READ)
    def ServiceUUIDs(self) -> "as":
        return [uuid("1818")]

    @dbus_property(access=PropertyAccess.READ)
    def LocalName(self) -> "s":
        return self.local_name

    @dbus_property(access=PropertyAccess.READ)
    def Discoverable(self) -> "b":
        return True

    @dbus_property(access=PropertyAccess.READ)
    def Appearance(self) -> "q":
        return 0x0484

    @method()
    def Release(self):
        LOG.warning("BlueZ released advertisement")
        self.released.set()


class ObjectManager(ServiceInterface):
    def __init__(self, service, chars):
        super().__init__("org.freedesktop.DBus.ObjectManager")
        self.service = service
        self.chars = chars

    @method()
    def GetManagedObjects(self) -> "a{oa{sa{sv}}}":
        objects = {
            SERVICE: {GATT: {
                "UUID": Variant("s", self.service.UUID),
                "Primary": Variant("b", True),
            }}
        }
        for path, char in self.chars:
            objects[path] = {CHAR: {
                "UUID": Variant("s", char.UUID),
                "Service": Variant("o", SERVICE),
                "Flags": Variant("as", char.Flags),
                "Value": Variant("ay", char.Value),
                "Notifying": Variant("b", char.Notifying),
            }}
        return objects


class BlueZPower:
    def __init__(self, adapter, name):
        self.adapter = "/org/bluez/" + adapter
        self.name = name
        self.bus = None
        self.gatt_manager = None
        self.ad_manager = None
        self.app_registered = False
        self.ad_registered = False
        self.measurement = Characteristic("2a63", ["notify"])
        self.chars = [
            (SERVICE + "/char0", self.measurement),
            (SERVICE + "/char1", Characteristic("2a65", ["read"], (0x0c).to_bytes(4, "little"))),
            # Other (location unknown); do not claim a specific physical location.
            (SERVICE + "/char2", Characteristic("2a5d", ["read"], b"\x00")),
        ]
        self.service = PowerService()
        self.advertisement = Advertisement(name)

    async def start(self):
        self.bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
        daemon = "org.freedesktop.DBus"
        path = "/org/freedesktop/DBus"
        bus_info = await self.bus.introspect(daemon, path)
        dbus = self.bus.get_proxy_object(daemon, path, bus_info).get_interface(daemon)
        # Bind to the unique owner so even a quick bluetoothd restart is detected.
        owner = await dbus.call_get_name_owner("org.bluez")
        intro = await self.bus.introspect(owner, self.adapter)
        obj = self.bus.get_proxy_object(owner, self.adapter, intro)
        props = obj.get_interface("org.freedesktop.DBus.Properties")
        self.props = props
        powered = await props.call_get("org.bluez.Adapter1", "Powered")
        if not powered.value:
            raise RuntimeError("Bluetooth is off; use bluetoothctl power on")
        self.gatt_manager = obj.get_interface("org.bluez.GattManager1")
        self.ad_manager = obj.get_interface("org.bluez.LEAdvertisingManager1")
        self.bus.export(ROOT, ObjectManager(self.service, self.chars))
        self.bus.export(SERVICE, self.service)
        for path, char in self.chars:
            self.bus.export(path, char)
        self.bus.export(ADV, self.advertisement)
        await self.gatt_manager.call_register_application(ROOT, {})
        self.app_registered = True
        await self.ad_manager.call_register_advertisement(ADV, {})
        self.ad_registered = True
        LOG.info("Advertising %s (Cycling Power 1818)", self.name)

    async def monitor(self):
        while True:
            await asyncio.sleep(5)
            powered = await asyncio.wait_for(
                self.props.call_get("org.bluez.Adapter1", "Powered"), 5
            )
            if not powered.value:
                raise RuntimeError("Bluetooth adapter powered off")

    async def close(self):
        if self.bus is None:
            return
        try:
            if self.ad_registered:
                try:
                    await asyncio.wait_for(
                        self.ad_manager.call_unregister_advertisement(ADV), 3
                    )
                except Exception as exc:
                    LOG.debug("Advertisement cleanup: %s", exc)
            if self.app_registered:
                try:
                    await asyncio.wait_for(
                        self.gatt_manager.call_unregister_application(ROOT), 3
                    )
                except Exception as exc:
                    LOG.debug("GATT cleanup: %s", exc)
        finally:
            self.bus.disconnect()
