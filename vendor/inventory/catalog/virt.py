# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""Container and VM tools of the "containers & VMs" section. Client versions only: nothing here talks
to a daemon, starts a VM or pulls an image (``colima`` is on the never-run list: presence only)."""

from __future__ import annotations

from .p0_more import HOME, PF, S
from .spec import ToolSpec as T

VIRT = (
    S("nerdctl", "container", "nerdctl version 2.0.0", "2.0.0", tier="P1", tags=("engine-client",)),
    S("incus", "container", "6.0.2", "6.0.2", tier="P1", tags=("lxd-family",)),
    S("lxc", "container", "5.21.2", "5.21.2", tier="P1", tags=("lxd-family",)),
    S("virsh", "container", "10.0.0", "10.0.0", tier="P1", tags=("kvm", "libvirt")),
    S("vagrant", "container", "Vagrant 2.4.1", "2.4.1", tier="P1", tags=("vm",)),
    S("vboxmanage", "container", "7.0.20r163906", "7.0.20", tier="P1", tags=("vm", "virtualbox"), exe=("VBoxManage",),
      win=(f"{PF}/Oracle/VirtualBox/VBoxManage.exe",), lin=("/usr/bin/VBoxManage",),
      mac=("/usr/local/bin/VBoxManage",)),
    T("colima", "container", tier="P1", version=None, tags=("engine", "vm"),
      lin=(f"{HOME}/.local/bin/colima",), mac=("/opt/homebrew/bin/colima", "/usr/local/bin/colima")),
)
