#!/usr/bin/env python3
"""
=============================================================================
 Hyprland Bluetooth Authentication & OBEX File Transfer Agent Daemon
 - Provides BlueZ Agent1 implementation for handling Passkeys, PINs, and
   Authorizations (Keyboards, Mice, Audio, Gamepads).
 - Provides BlueZ OBEX Agent1 and Transfer monitoring for incoming file
   transfers, auto-saving to ~/Bluetooth with interactive desktop notifications.
 - Includes background watcher to guarantee notifications whenever a file
   finishes downloading into ~/Bluetooth.
=============================================================================
"""

import os
import sys
import time
import subprocess
import signal
import threading
import dbus
import dbus.service
import dbus.mainloop.glib
from gi.repository import GLib

AGENT_PATH = "/org/bluez/hyprland_agent"
OBEX_AGENT_PATH = "/org/bluez/obex/hyprland_agent"
CAPABILITY = "KeyboardDisplay"
BT_DIR = os.path.expanduser("~/Bluetooth")


class BluetoothAgent(dbus.service.Object):
    def __init__(self, bus, path):
        super().__init__(bus, path)
        self.bus = bus

    def _get_device_name(self, device_path):
        try:
            dev_obj = self.bus.get_object("org.bluez", device_path)
            props = dbus.Interface(dev_obj, "org.freedesktop.DBus.Properties")
            return str(props.Get("org.bluez.Device1", "Alias") or props.Get("org.bluez.Device1", "Name") or "Device")
        except Exception:
            return "Bluetooth Device"

    def _notify(self, title, message, urgency="normal", timeout=15000):
        try:
            subprocess.Popen([
                "notify-send",
                "-a", "Bluetooth",
                "-i", "bluetooth",
                "-u", urgency,
                "-t", str(timeout),
                title,
                message
            ])
        except Exception:
            pass

    def _prompt_user(self, title, message, timeout=25):
        """Prompt user via interactive notification with action buttons."""
        try:
            res = subprocess.run(
                [
                    "notify-send",
                    "-a", "Bluetooth",
                    "-i", "bluetooth",
                    "-u", "critical",
                    "-t", str(timeout * 1000),
                    "--action=default=Allow",
                    "--action=allow=Allow",
                    "--action=deny=Deny",
                    title,
                    message
                ],
                capture_output=True,
                text=True,
                timeout=timeout
            )
            out = res.stdout.strip().lower()
            return out in ("default", "allow", "0")
        except Exception:
            return False

    def _is_device_trusted(self, device_path):
        try:
            dev_obj = self.bus.get_object("org.bluez", device_path)
            props = dbus.Interface(dev_obj, "org.freedesktop.DBus.Properties")
            return bool(props.Get("org.bluez.Device1", "Trusted"))
        except Exception:
            return False

    def _set_device_trusted(self, device_path, trusted=True):
        try:
            dev_obj = self.bus.get_object("org.bluez", device_path)
            props = dbus.Interface(dev_obj, "org.freedesktop.DBus.Properties")
            props.Set("org.bluez.Device1", "Trusted", dbus.Boolean(trusted))
        except Exception:
            pass

    @dbus.service.method("org.bluez.Agent1", in_signature="", out_signature="")
    def Release(self):
        pass

    @dbus.service.method("org.bluez.Agent1", in_signature="os", out_signature="")
    def AuthorizeService(self, device, uuid):
        dev_name = self._get_device_name(device)
        if self._is_device_trusted(device):
            return

        is_hid = "1124" in uuid.lower() or "1812" in uuid.lower()
        svc_desc = "Keyboard/Mouse Input (HID)" if is_hid else "Bluetooth Service"

        allowed = self._prompt_user(
            f"󰌌 Authorize {svc_desc}",
            f"Device '{dev_name}' is requesting {svc_desc} access. Allow?"
        )
        if not allowed:
            raise dbus.exceptions.DBusException("Service authorization rejected", name="org.bluez.Error.Rejected")
        self._set_device_trusted(device, True)

    @dbus.service.method("org.bluez.Agent1", in_signature="o", out_signature="s")
    def RequestPinCode(self, device):
        dev_name = self._get_device_name(device)
        self._notify("󰂯 Bluetooth Pairing", f"Device '{dev_name}' requested PIN. Providing default PIN '0000'.", timeout=10000)
        self._set_device_trusted(device, True)
        return "0000"

    @dbus.service.method("org.bluez.Agent1", in_signature="o", out_signature="u")
    def RequestPasskey(self, device):
        dev_name = self._get_device_name(device)
        self._notify("󰂯 Bluetooth Pairing", f"Device '{dev_name}' requested passkey. Providing default passkey '000000'.", timeout=10000)
        self._set_device_trusted(device, True)
        return dbus.UInt32(0)

    @dbus.service.method("org.bluez.Agent1", in_signature="ouq", out_signature="")
    def DisplayPasskey(self, device, passkey, entered):
        dev_name = self._get_device_name(device)
        passkey_str = f"{passkey:06d}"
        self._notify(
            f"󰌌 Pair Keyboard: {dev_name}",
            f"Type {passkey_str} on the keyboard and press Enter.",
            urgency="critical",
            timeout=30000
        )

    @dbus.service.method("org.bluez.Agent1", in_signature="os", out_signature="")
    def DisplayPinCode(self, device, pincode):
        dev_name = self._get_device_name(device)
        self._notify(
            f"󰂯 Pair Device: {dev_name}",
            f"PIN Code: {pincode}",
            urgency="critical",
            timeout=30000
        )

    @dbus.service.method("org.bluez.Agent1", in_signature="ou", out_signature="")
    def RequestConfirmation(self, device, passkey):
        dev_name = self._get_device_name(device)
        passkey_str = f"{passkey:06d}"
        allowed = self._prompt_user(
            f"󰂯 Bluetooth Pairing Request",
            f"Pair with '{dev_name}'?\nConfirm passkey matches on device: {passkey_str}"
        )
        if not allowed:
            raise dbus.exceptions.DBusException("Pairing rejected by user", name="org.bluez.Error.Rejected")
        self._set_device_trusted(device, True)

    @dbus.service.method("org.bluez.Agent1", in_signature="o", out_signature="")
    def RequestAuthorization(self, device):
        dev_name = self._get_device_name(device)
        if self._is_device_trusted(device):
            return
        allowed = self._prompt_user(
            f"󰂯 Authorize Device",
            f"Do you want to trust and connect device '{dev_name}'?"
        )
        if not allowed:
            raise dbus.exceptions.DBusException("Authorization rejected by user", name="org.bluez.Error.Rejected")
        self._set_device_trusted(device, True)

    @dbus.service.method("org.bluez.Agent1", in_signature="", out_signature="")
    def Cancel(self):
        pass


class ObexAgent(dbus.service.Object):
    """BlueZ OBEX Agent for receiving files into ~/Bluetooth."""
    def __init__(self, bus, path):
        super().__init__(bus, path)
        self.bus = bus
        self.active_transfers = {}

    def _get_unique_path(self, filename):
        os.makedirs(BT_DIR, exist_ok=True)
        base, ext = os.path.splitext(filename)
        candidate = os.path.join(BT_DIR, filename)
        counter = 1
        while os.path.exists(candidate):
            candidate = os.path.join(BT_DIR, f"{base} ({counter}){ext}")
            counter += 1
        return candidate

    @dbus.service.method("org.bluez.obex.Agent1", in_signature="o", out_signature="s")
    def AuthorizePush(self, transfer):
        try:
            t_obj = self.bus.get_object("org.bluez.obex", transfer)
            props = dbus.Interface(t_obj, "org.freedesktop.DBus.Properties")
            name = str(props.Get("org.bluez.obex.Transfer1", "Name") or "unnamed_file")
            try:
                size = int(props.Get("org.bluez.obex.Transfer1", "Size"))
                size_str = f" ({size // 1024} KB)" if size > 0 else ""
            except Exception:
                size_str = ""

            target_path = self._get_unique_path(name)
            self.active_transfers[str(transfer)] = {
                "name": name,
                "target_path": target_path
            }

            subprocess.Popen([
                "notify-send",
                "-a", "Bluetooth",
                "-i", "document-save",
                "-t", "10000",
                "󰂯 Receiving Bluetooth File",
                f"Receiving '{name}'{size_str}...\nSaving to ~/Bluetooth"
            ])
            return target_path
        except Exception:
            return self._get_unique_path("received_file")

    @dbus.service.method("org.bluez.obex.Agent1", in_signature="", out_signature="")
    def Cancel(self):
        pass


def notify_received(file_path, file_name):
    """Display interactive notification when a file is received."""
    def _wait_action():
        try:
            proc = subprocess.Popen([
                "notify-send",
                "-a", "Bluetooth",
                "-i", "document-save",
                "-u", "normal",
                "-t", "25000",
                "--action=open=Open File",
                "--action=folder=Open Bluetooth Folder",
                "󰄬 Bluetooth File Received",
                f"'{file_name}' saved to ~/Bluetooth"
            ], stdout=subprocess.PIPE, text=True)
            out, _ = proc.communicate()
            act = out.strip().lower()
            if act in ("open", "default", "0"):
                subprocess.Popen(["xdg-open", file_path])
            elif act in ("folder", "1"):
                subprocess.Popen(["dolphin", BT_DIR])
        except Exception:
            pass
    threading.Thread(target=_wait_action, daemon=True).start()


def start_directory_watcher(notified_files):
    """Watch ~/Bluetooth directory to guarantee notifications on file receipt."""
    def _watch():
        os.makedirs(BT_DIR, exist_ok=True)
        known_sizes = {}
        # Pre-populate with existing files so we don't spam notifications
        try:
            for f in os.listdir(BT_DIR):
                p = os.path.join(BT_DIR, f)
                if os.path.isfile(p):
                    notified_files.add(p)
        except Exception:
            pass

        while True:
            try:
                time.sleep(1.5)
                if not os.path.isdir(BT_DIR):
                    continue
                current_files = os.listdir(BT_DIR)
                for f in current_files:
                    path = os.path.join(BT_DIR, f)
                    if not os.path.isfile(path) or path in notified_files:
                        continue
                    try:
                        sz = os.path.getsize(path)
                    except Exception:
                        continue
                    if path not in known_sizes:
                        known_sizes[path] = (sz, time.time())
                    else:
                        prev_sz, first_seen = known_sizes[path]
                        now = time.time()
                        # If file size is stable for >= 1.5s and size > 0
                        if sz == prev_sz and (now - first_seen) >= 1.5:
                            notified_files.add(path)
                            known_sizes.pop(path, None)
                            notify_received(path, f)
                        elif sz != prev_sz:
                            known_sizes[path] = (sz, now)
            except Exception:
                time.sleep(2)

    t = threading.Thread(target=_watch, daemon=True)
    t.start()


def setup_obex_services(session_bus, notified_files):
    """Register OBEX agent and setup transfer monitor signals."""
    obex_agent = None
    obex_mgr = None

    try:
        obex_agent = ObexAgent(session_bus, OBEX_AGENT_PATH)
        obex_mgr = dbus.Interface(
            session_bus.get_object("org.bluez.obex", "/org/bluez/obex"),
            "org.bluez.obex.AgentManager1"
        )
        try:
            obex_mgr.UnregisterAgent(OBEX_AGENT_PATH)
        except Exception:
            pass
        obex_mgr.RegisterAgent(OBEX_AGENT_PATH)
    except Exception as e:
        sys.stderr.write(f"Note: OBEX agent registration deferred or unavailable: {e}\n")

    active_transfers = {}

    def on_transfer_props_changed(iface, changed, invalidated, path=None):
        if iface != "org.bluez.obex.Transfer1":
            return
        status = str(changed.get("Status", ""))
        if not status:
            return

        transfer_str = str(path)
        info = active_transfers.get(transfer_str) or (obex_agent.active_transfers.get(transfer_str) if obex_agent else None) or {}

        if status == "complete":
            final_path = str(changed.get("Filename", "")) or info.get("target_path") or ""
            name = info.get("name") or (os.path.basename(final_path) if final_path else "File")
            if not final_path:
                final_path = os.path.join(BT_DIR, name)
            if final_path not in notified_files:
                notified_files.add(final_path)
                notify_received(final_path, name)
            active_transfers.pop(transfer_str, None)
            if obex_agent:
                obex_agent.active_transfers.pop(transfer_str, None)
        elif status == "error":
            name = info.get("name", "File")
            subprocess.Popen([
                "notify-send",
                "-a", "Bluetooth",
                "-i", "dialog-error",
                "-u", "critical",
                "-t", "10000",
                "❌ Bluetooth Transfer Failed",
                f"Failed receiving '{name}'"
            ])
            active_transfers.pop(transfer_str, None)
            if obex_agent:
                obex_agent.active_transfers.pop(transfer_str, None)

    def on_interfaces_added(path, interfaces):
        if "org.bluez.obex.Transfer1" in interfaces:
            t = interfaces["org.bluez.obex.Transfer1"]
            name = str(t.get("Name", "File"))
            try:
                size = int(t.get("Size", 0))
                size_str = f" ({size // 1024} KB)" if size > 0 else ""
            except Exception:
                size_str = ""
            active_transfers[str(path)] = {
                "name": name,
                "target_path": str(t.get("Filename", ""))
            }
            if not obex_agent or str(path) not in obex_agent.active_transfers:
                subprocess.Popen([
                    "notify-send",
                    "-a", "Bluetooth",
                    "-i", "document-save",
                    "-t", "8000",
                    "󰂯 Receiving Bluetooth File",
                    f"Receiving '{name}'{size_str}...\nSaving to ~/Bluetooth"
                ])

    try:
        session_bus.add_signal_receiver(
            on_interfaces_added,
            signal_name="InterfacesAdded",
            dbus_interface="org.freedesktop.DBus.ObjectManager"
        )
        session_bus.add_signal_receiver(
            on_transfer_props_changed,
            signal_name="PropertiesChanged",
            dbus_interface="org.freedesktop.DBus.Properties",
            path_keyword="path"
        )
    except Exception as e:
        sys.stderr.write(f"Note: OBEX signal monitor could not be attached: {e}\n")

    return obex_agent, obex_mgr


def run_agent():
    # Ensure single instance
    lock_file = "/tmp/hypr_bt_agent.lock"
    try:
        lock_fd = os.open(lock_file, os.O_CREAT | os.O_RDWR)
        import fcntl
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except Exception:
        # Already running
        sys.exit(0)

    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    system_bus = dbus.SystemBus()
    session_bus = dbus.SessionBus()

    # Track files already notified to avoid duplicates
    notified_files = set()

    # BlueZ System Agent
    agent = BluetoothAgent(system_bus, AGENT_PATH)

    try:
        manager = dbus.Interface(system_bus.get_object("org.bluez", "/org/bluez"), "org.bluez.AgentManager1")
        try:
            manager.UnregisterAgent(AGENT_PATH)
        except Exception:
            pass
        manager.RegisterAgent(AGENT_PATH, CAPABILITY)
        manager.RequestDefaultAgent(AGENT_PATH)
    except Exception as e:
        sys.stderr.write(f"Failed to register BlueZ agent: {e}\n")
        sys.exit(1)

    # OBEX Session Agent & D-Bus Monitor
    obex_agent, obex_mgr = setup_obex_services(session_bus, notified_files)

    # Start directory watcher as secondary guarantee
    start_directory_watcher(notified_files)

    loop = GLib.MainLoop()

    def signal_handler(signum, frame):
        try:
            manager.UnregisterAgent(AGENT_PATH)
        except Exception:
            pass
        if obex_mgr:
            try:
                obex_mgr.UnregisterAgent(OBEX_AGENT_PATH)
            except Exception:
                pass
        loop.quit()

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    try:
        loop.run()
    except Exception:
        pass


if __name__ == "__main__":
    run_agent()
