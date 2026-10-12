#!/usr/bin/env python3
"""
=============================================================================
 Hyprland Bluetooth File Sender
 Sends files to paired Bluetooth devices using BlueZ OBEX (Object Push Profile).
 Supports CLI arguments, zenity file chooser, interactive device picker,
 desktop notifications with progress tracking, and error recovery.
=============================================================================
"""

import os
import sys
import argparse
import subprocess
import signal
import time
import dbus
import dbus.mainloop.glib
from gi.repository import GLib


def notify(title, message, urgency="normal", icon="preferences-system-bluetooth", timeout=8000, notif_id=None):
    """Send or update a desktop notification via notify-send."""
    cmd = [
        "notify-send",
        "-a", "Bluetooth",
        "-i", icon,
        "-u", urgency,
        "-t", str(timeout)
    ]
    if notif_id:
        cmd.extend(["-r", str(notif_id)])
    cmd.extend([title, message])
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
        # If notify-send supports -p, return id
        out = proc.stdout.strip()
        return int(out) if out.isdigit() else notif_id
    except Exception:
        return None


def get_paired_devices():
    """Retrieve list of paired Bluetooth devices from BlueZ system bus."""
    devices = []
    try:
        bus = dbus.SystemBus()
        mgr = dbus.Interface(bus.get_object("org.bluez", "/"), "org.freedesktop.DBus.ObjectManager")
        objects = mgr.GetManagedObjects()
        for path, ifaces in objects.items():
            if "org.bluez.Device1" in ifaces:
                props = ifaces["org.bluez.Device1"]
                if props.get("Paired", False):
                    addr = str(props.get("Address", ""))
                    name = str(props.get("Alias", props.get("Name", addr)))
                    connected = bool(props.get("Connected", False))
                    icon = str(props.get("Icon", "bluetooth"))
                    devices.append({
                        "mac": addr,
                        "name": name,
                        "connected": connected,
                        "icon": icon
                    })
    except Exception as e:
        sys.stderr.write(f"Error querying BlueZ devices: {e}\n")
    return devices


def pick_files_zenity():
    """Prompt user to select files using zenity."""
    try:
        res = subprocess.run(
            [
                "zenity",
                "--file-selection",
                "--multiple",
                "--separator=|",
                "--title=Select File(s) to Send via Bluetooth",
                f"--filename={os.path.expanduser('~')}/"
            ],
            capture_output=True,
            text=True
        )
        if res.returncode == 0 and res.stdout.strip():
            return [f.strip() for f in res.stdout.strip().split("|") if f.strip()]
    except Exception:
        pass
    return []


def pick_device_zenity(devices):
    """Prompt user to select a target device using zenity."""
    if not devices:
        return None

    # Construct arguments for zenity --list
    cmd = [
        "zenity",
        "--list",
        "--title=Send File via Bluetooth",
        "--text=Select destination Bluetooth device:",
        "--column=MAC Address",
        "--column=Device Name",
        "--column=Status",
        "--height=320",
        "--width=480"
    ]
    for d in devices:
        status = "Connected" if d["connected"] else "Paired"
        cmd.extend([d["mac"], d["name"], status])

    try:
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode == 0 and res.stdout.strip():
            chosen_mac = res.stdout.strip()
            for d in devices:
                if d["mac"] == chosen_mac:
                    return d
    except Exception:
        pass
    return None


def pick_device_cli(devices):
    """Terminal fallback for picking a target device."""
    print("\nPaired Bluetooth Devices:")
    for idx, d in enumerate(devices, 1):
        status = " (Connected)" if d["connected"] else ""
        print(f"  [{idx}] {d['name']} ({d['mac']}){status}")
    print()
    try:
        val = input(f"Select device [1-{len(devices)}] (or Ctrl+C to cancel): ").strip()
        idx = int(val) - 1
        if 0 <= idx < len(devices):
            return devices[idx]
    except Exception:
        pass
    return None


def format_size(bytes_val):
    """Format bytes to human readable string."""
    for unit in ['B', 'KB', 'MB', 'GB']:
        if bytes_val < 1024.0:
            return f"{bytes_val:.1f} {unit}"
        bytes_val /= 1024.0
    return f"{bytes_val:.1f} TB"


def ensure_obex_service():
    """Ensure systemd user obex.service is active."""
    try:
        res = subprocess.run(
            ["systemctl", "--user", "is-active", "--quiet", "obex.service"],
            timeout=2
        )
        if res.returncode != 0:
            subprocess.run(["systemctl", "--user", "start", "obex.service"], timeout=5)
    except Exception:
        pass


class ObexFileTransfer:
    def __init__(self, target_mac, target_name):
        self.target_mac = target_mac
        self.target_name = target_name
        self.session_bus = dbus.SessionBus()
        self.client = dbus.Interface(
            self.session_bus.get_object("org.bluez.obex", "/org/bluez/obex"),
            "org.bluez.obex.Client1"
        )
        self.session_path = None
        self.transfer_path = None
        self.loop = None
        self.status = None
        self.error_message = None
        self.last_percent = -1
        self.total_size = 0
        self.transferred = 0

    def cleanup(self):
        if self.session_path:
            try:
                self.client.RemoveSession(self.session_path)
            except Exception:
                pass
            self.session_path = None

    def send_file(self, file_path):
        abs_path = os.path.abspath(file_path)
        if not os.path.isfile(abs_path):
            notify("󰂯 File Not Found", f"File '{file_path}' does not exist.", urgency="critical")
            return False

        file_name = os.path.basename(abs_path)
        self.total_size = os.path.getsize(abs_path)
        size_str = format_size(self.total_size)

        notify(
            "󰂯 Connecting via Bluetooth",
            f"Connecting to {self.target_name}...\nPlease accept the request on the device.",
            timeout=10000
        )

        try:
            # Create OBEX session for OPP
            self.session_path = self.client.CreateSession(self.target_mac, {"Target": "opp"}, timeout=30)
        except Exception as e:
            err_str = str(e)
            if "NoReply" in err_str:
                msg = f"Device '{self.target_name}' did not respond. Is Bluetooth on and discoverable?"
            else:
                msg = f"Failed to connect to '{self.target_name}': {err_str}"
            notify("󰂯 Connection Failed", msg, urgency="critical", timeout=12000)
            return False

        try:
            session_obj = self.session_bus.get_object("org.bluez.obex", self.session_path)
            opp = dbus.Interface(session_obj, "org.bluez.obex.ObjectPush1")

            self.transfer_path, props = opp.SendFile(abs_path)
            self.status = "active"

            notify(
                "󰂯 Sending File",
                f"Sending '{file_name}' ({size_str}) to {self.target_name}...",
                timeout=15000
            )

            self.loop = GLib.MainLoop()

            # Signal receiver for property changes on Transfer1
            def on_properties_changed(iface, changed, invalidated):
                if iface != "org.bluez.obex.Transfer1":
                    return

                if "Transferred" in changed:
                    self.transferred = int(changed["Transferred"])

                if "Status" in changed:
                    self.status = str(changed["Status"])
                    if self.status in ("complete", "error"):
                        self.loop.quit()

            match = self.session_bus.add_signal_receiver(
                on_properties_changed,
                signal_name="PropertiesChanged",
                dbus_interface="org.freedesktop.DBus.Properties",
                path=self.transfer_path
            )

            # Timeout watchdog: 5 minutes max per file or if stalled
            def watchdog():
                if self.status == "active":
                    self.status = "error"
                    self.error_message = "Transfer timed out"
                    self.loop.quit()
                return False

            GLib.timeout_add_seconds(300, watchdog)

            self.loop.run()
            match.remove()

            if self.status == "complete":
                notify(
                    "󰄬 File Sent Successfully",
                    f"'{file_name}' was successfully sent to {self.target_name}.",
                    urgency="normal",
                    timeout=10000
                )
                return True
            else:
                err_text = self.error_message or "Transfer was canceled or rejected on the receiver."
                notify(
                    "❌ Bluetooth Transfer Failed",
                    f"Could not send '{file_name}': {err_text}",
                    urgency="critical",
                    timeout=12000
                )
                return False

        except Exception as e:
            notify("❌ Bluetooth Transfer Failed", f"Error: {e}", urgency="critical")
            return False
        finally:
            self.cleanup()


def main():
    parser = argparse.ArgumentParser(
        description="Send files to Bluetooth devices using BlueZ OBEX OPP"
    )
    parser.add_argument(
        "-d", "--device",
        help="Destination Bluetooth device MAC address (e.g. AA:BB:CC:DD:EE:FF)"
    )
    parser.add_argument(
        "-i", "--interactive",
        action="store_true",
        help="Always prompt to select device even if only one is available"
    )
    parser.add_argument(
        "files",
        nargs="*",
        help="Path(s) to file(s) to send"
    )

    args = parser.parse_args()

    ensure_obex_service()

    files = [f for f in args.files if f]
    if not files:
        # Prompt user to select files via zenity
        files = pick_files_zenity()

    if not files:
        sys.exit(0)

    # Validate files exist
    valid_files = []
    for f in files:
        if os.path.isfile(f):
            valid_files.append(os.path.abspath(f))
        else:
            notify("󰂯 File Not Found", f"Cannot find '{f}'", urgency="critical")

    if not valid_files:
        sys.exit(1)

    devices = get_paired_devices()
    target_device = None

    if args.device:
        # User specified device on CLI
        match_mac = args.device.upper().strip()
        for d in devices:
            if d["mac"].upper() == match_mac:
                target_device = d
                break
        if not target_device:
            target_device = {"mac": match_mac, "name": match_mac, "connected": False}
    else:
        if not devices:
            notify(
                "󰂯 No Paired Devices",
                "No paired Bluetooth devices found.\nPlease pair your device using the Connectivity Menu first.",
                urgency="critical",
                timeout=12000
            )
            sys.exit(1)

        # Check if we should prompt
        is_gui = bool(os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY"))
        if is_gui:
            target_device = pick_device_zenity(devices)
        else:
            target_device = pick_device_cli(devices)

        if not target_device:
            sys.exit(0)

    # Initialize DBus MainLoop
    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)

    transfer = ObexFileTransfer(target_device["mac"], target_device["name"])

    def handle_sigint(signum, frame):
        transfer.cleanup()
        sys.exit(1)

    signal.signal(signal.SIGINT, handle_sigint)
    signal.signal(signal.SIGTERM, handle_sigint)

    all_ok = True
    for file_to_send in valid_files:
        ok = transfer.send_file(file_to_send)
        if not ok:
            all_ok = False

    sys.exit(0 if all_ok else 1)


if __name__ == "__main__":
    main()
