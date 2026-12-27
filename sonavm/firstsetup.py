"""Windows by itself: the discs go away when the setup is finished.

A machine made with "Install Windows by itself" has three discs in it:
the Windows installer, the Windows drivers disc (virtio-win) and the
small setup disc (unattend.py), whose answer file holds the Windows
password. The first sign-in script writes "Finished." to
C:\\Sona\\setup.log after the drivers, the guest agent and NVDA. Once the
guest agent answers and that line is there, the main window calls
finish(): every CD and DVD drive is ejected, at once and in the saved
settings, the setup disc file is deleted, and the machine is marked
unattended="done". As vmctl does at the end of its Windows installs
(github.com/sona-groop/vmctl-accessible-vms); written anew here.

The drives themselves stay, empty, for discs the person puts in later.
"""
from pathlib import Path

from . import machinexml as mx
from . import winshares

LOG_PATH = "C:\\Sona\\setup.log"


def waiting(root):
    """True while the Windows setup of this machine is not finished.
    "pending" too: the window marks it "started" when it starts the new
    machine, but a machine whose first start failed and was started
    again some other way stays "pending"."""
    return mx.mark_get(root, "unattended") in ("pending", "started")


def finished(domain):
    """True when the first sign-in script wrote its last line."""
    try:
        text = winshares.read_file(domain, LOG_PATH)
    except winshares.AgentError:
        return False
    return any(line.rstrip().endswith(" Finished.") for line in text.splitlines())


def in_snapshots(domain, path):
    try:
        return any(path in snap.getXMLDesc(0) for snap in domain.listAllSnapshots(0))
    except winshares.LibvirtError:
        return False


def in_other_machines(domain, path):
    try:
        for other in domain.connect().listAllDomains(0):
            if other.UUIDString() == domain.UUIDString():
                continue
            if path in other.XMLDesc(winshares.INACTIVE):
                return True
    except winshares.LibvirtError:
        return False
    return False


def finish(domain):
    """Eject every disc, delete the setup disc, mark the setup done.
    Returns (names of the ejected discs, what happened to the setup
    disc: "deleted", "kept" or None)."""
    ejected = []
    if domain.isActive():
        live = mx.parse(domain.XMLDesc(0))
        for drive in mx.list_disks(live, "cdrom"):
            if drive["path"]:
                node = mx.set_media(live, drive["target"], None)
                domain.updateDeviceFlags(mx.device_xml(node), winshares.AFFECT_LIVE)
                ejected.append(Path(drive["path"]).name)
    root = mx.parse(domain.XMLDesc(winshares.INACTIVE))
    for drive in mx.list_disks(root, "cdrom"):
        if drive["path"]:
            mx.set_media(root, drive["target"], None)
            name = Path(drive["path"]).name
            if name not in ejected:
                ejected.append(name)
    setup = mx.mark_get(root, "setup-disc")
    mx.mark(root, unattended="done", setup_disc=None)
    domain.connect().defineXML(mx.to_string(root))
    disc = None
    if setup and Path(setup).exists():
        if in_snapshots(domain, setup) or in_other_machines(domain, setup):
            # A snapshot from during the setup, or a clone, still needs it.
            mx.mark(root, setup_disc=setup)
            domain.connect().defineXML(mx.to_string(root))
            disc = "kept"
        else:
            Path(setup).unlink(missing_ok=True)
            disc = "deleted"
    return ejected, disc


def told(name, ejected, disc):
    text = f"{name}: Windows setup is finished."
    if ejected:
        text += " Ejected " + ", ".join(ejected) + "."
    if disc == "deleted":
        text += " The setup disc, which held the Windows password, was deleted."
    elif disc == "kept":
        text += " The setup disc, which holds the Windows password, was kept, because a snapshot or another machine uses it."
    return text


class Watcher:
    """Called every few seconds with the person's running machines;
    returns what to tell the person, as (state, text)."""

    def __init__(self, finished=None, finish=None):
        self.finished = finished or globals()["finished"]
        self.finish = finish or globals()["finish"]

    def step(self, domains):
        events = []
        for domain in domains:
            try:
                root = mx.parse(domain.XMLDesc(winshares.INACTIVE))
                if not waiting(root) or not domain.isActive() or not self.finished(domain):
                    continue
                ejected, disc = self.finish(domain)
                events.append(("done", told(domain.name(), ejected, disc)))
            except (winshares.LibvirtError, OSError, ValueError) as exc:
                events.append(("failed", f"{domain.name()}: the setup discs could not be ejected: {exc}. "
                                         "Settings, CD and DVD drives can eject them."))
        return events
