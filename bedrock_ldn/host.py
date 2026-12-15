"""LDN access point orchestration for Minecraft Bedrock."""

from __future__ import annotations

import contextlib
import logging
import os
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import ldn
import trio

from .bds import DEFAULT_BDS_VERSION, BedrockServer, configure_bds, ensure_bds
from .protocol import (
    MC_APP_VERSION,
    MC_LDN_PASSPHRASE,
    MC_LOCAL_COMMUNICATION_ID,
    MC_MAX_PARTICIPANTS,
    MC_SCENE_ID,
    build_advertise_data,
    query_raknet_pong,
)

logger = logging.getLogger("bedrock_ldn")

NetworkFactory = Callable[
    [ldn.CreateNetworkParam],
    contextlib.AbstractAsyncContextManager[ldn.APNetwork],
]


@dataclass
class HostConfig:
    nsa_id: int
    keys_path: Path = Path("switch/prod.keys")
    phy: str = "phy0"
    ifname: str = "ldn"
    ifname_active: str = "ldn-ack"
    ifname_tap: str = "ldn-tap"
    channel: int = 6
    protocol: int = 3
    max_participants: int = MC_MAX_PARTICIPANTS
    host_name: str = "BedrockLDN"
    world_name: str = "BedrockLDN World"
    port: int = 19132
    server_dir: Path = Path("server")
    save_dir: Path = Path("save")
    bds_version: str = DEFAULT_BDS_VERSION
    bds_url: str | None = None
    no_server: bool = False
    verbose: bool = False


def build_network_param(
    config: HostConfig,
    keys: dict[str, bytes],
    advertise_data: bytes,
) -> ldn.CreateNetworkParam:
    """Create the ldn.CreateNetworkParam configured for Minecraft Switch."""
    param = ldn.CreateNetworkParam()
    param.keys = keys
    param.phyname = config.phy
    param.ifname = config.ifname
    param.ifname_active = config.ifname_active
    param.ifname_tap = config.ifname_tap
    param.local_communication_id = MC_LOCAL_COMMUNICATION_ID
    param.scene_id = MC_SCENE_ID
    param.max_participants = config.max_participants
    param.app_version = MC_APP_VERSION
    param.security_mode = ldn.SECURITY_MODE_PROD
    param.password = MC_LDN_PASSPHRASE
    param.channel = config.channel
    param.protocol = config.protocol
    param.version = 4 if config.protocol == 3 else 3
    param.platform = ldn.PLATFORM_OUNCE if config.protocol == 3 else ldn.PLATFORM_NX
    param.name = config.host_name.encode("utf-8")[:31]
    param.application_data = advertise_data
    return param


@contextlib.contextmanager
def _firewalld_trust(ifname: str):
    """Temporarily trust the LDN TAP interface in firewalld so UDP reaches BDS."""
    fw = shutil.which("firewall-cmd")
    added = False
    if fw:
        res = subprocess.run(
            [fw, "--zone=trusted", f"--add-interface={ifname}"],
            capture_output=True,
            text=True,
        )
        added = res.returncode == 0
    try:
        yield
    finally:
        if added and fw:
            subprocess.run(
                [fw, "--zone=trusted", f"--remove-interface={ifname}"],
                capture_output=True,
                text=True,
            )


def _tune_tap_queue(ifname: str, txqueuelen: int = 128) -> None:
    """Keep TAP queue shallow so large resource pack bursts don't starve RakNet keepalives."""
    ip_bin = shutil.which("ip")
    if ip_bin:
        subprocess.run(
            [ip_bin, "link", "set", "dev", ifname, "txqueuelen", str(txqueuelen)],
            capture_output=True,
            text=True,
        )


_RADIOTAP_F_FCS = 0x10


def _patch_ldn_radiotap_fcs() -> None:
    """Strip trailing 4-byte FCS when IEEE80211_RADIOTAP_F_FCS is set.

    kinnay/LDN's RadiotapFrame.decode() leaves the 4-byte FCS attached to
    self.data, causing decode_elements() to reject incoming Probe/Association
    requests on drivers that append FCS in monitor mode (e.g. 8188eu).
    """
    from ldn import wlan

    if getattr(wlan.RadiotapFrame.decode, "_bedrop_fcs_patched", False):
        return

    orig_decode = wlan.RadiotapFrame.decode

    def _decode_strip_fcs(self: wlan.RadiotapFrame, data: bytes) -> None:
        orig_decode(self, data)
        if self.flags is not None and (self.flags & _RADIOTAP_F_FCS) and len(self.data) >= 4:
            self.data = self.data[:-4]

    _decode_strip_fcs._bedrop_fcs_patched = True  # type: ignore[attr-defined]
    wlan.RadiotapFrame.decode = _decode_strip_fcs  # type: ignore[method-assign]


async def run_host(
    config: HostConfig,
    *,
    network_factory: NetworkFactory | None = None,
) -> None:
    """Start Bedrock Dedicated Server (unless --no-server) and host the LDN network."""
    if os.geteuid() != 0:
        raise PermissionError("Root privileges are required (run with sudo -E).")

    keys = ldn.load_keys(str(config.keys_path.expanduser()))
    server: BedrockServer | None = None

    if not config.no_server:
        ensure_bds(config.server_dir, version=config.bds_version, url=config.bds_url)
        configure_bds(
            config.server_dir,
            config.save_dir,
            world_name=config.world_name,
            port=config.port,
            max_players=config.max_participants,
        )
        server = BedrockServer(config.server_dir, verbose=config.verbose)
        server.start()

    try:
        info = query_raknet_pong(
            port=config.port,
            fallback_version=(server.version if server and server.version else "1.26.62"),
            fallback_name=config.world_name,
        )
        logger.info("BDS ready: %s (protocol %d, port %d)", info.version, info.protocol, config.port)

        adv = build_advertise_data(
            host_nsa_id=config.nsa_id,
            host_name=config.host_name,
            world_name=config.world_name or info.name,
            game_version=info.version,
            raknet_guid=info.guid,
            port=config.port,
            protocol_version=info.protocol,
            max_players=config.max_participants,
        )
        param = build_network_param(config, keys, adv)
        _patch_ldn_radiotap_fcs()
        create_net = network_factory or ldn.create_network

        async with create_net(param) as network:
            _tune_tap_queue(config.ifname_tap)
            with _firewalld_trust(config.ifname_tap):
                host_ip = network.participant().ip_address
                logger.info(
                    'LDN live: "%s" as %s (%016x) ch%d proto=%d (%s:%d)',
                    config.world_name or info.name,
                    config.host_name,
                    config.nsa_id,
                    config.channel,
                    config.protocol,
                    host_ip,
                    config.port,
                )

                async with trio.open_nursery() as nursery:
                    if server is not None:
                        nursery.start_soon(server.pump_logs)

                    while True:
                        event = await network.next_event()
                        if isinstance(event, ldn.JoinEvent):
                            p = event.participant
                            logger.info(
                                "+ %s joined (%s, %s)",
                                p.name.decode("utf-8", errors="replace"),
                                p.mac_address,
                                p.ip_address,
                            )
                        elif isinstance(event, ldn.LeaveEvent):
                            p = event.participant
                            logger.info(
                                "- %s left (%s, %s)",
                                p.name.decode("utf-8", errors="replace"),
                                p.mac_address,
                                p.ip_address,
                            )
    finally:
        if server is not None:
            server.stop()
