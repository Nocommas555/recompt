from recompt.pkgmgr import apt, dnf, pacman
from recompt.pkgmgr.linux import LinuxAdapter

ADAPTERS: dict[str, LinuxAdapter] = {a.name: a for a in (apt.ADAPTER, dnf.ADAPTER, pacman.ADAPTER)}
