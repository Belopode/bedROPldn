"""Minecraft Switch LDN advertiseData encoding and RakNet server ping."""

from __future__ import annotations

import socket
import struct
import time
from dataclasses import dataclass

# Minecraft for Nintendo Switch LDN constants
MC_LOCAL_COMMUNICATION_ID = 0x0100D71004694000
MC_SCENE_ID = 1
MC_APP_VERSION = 0
MC_MAX_PARTICIPANTS = 8
MC_LDN_PASSPHRASE = bytes.fromhex("2d2088a5249cd6e4d85092ed525a994c")

RAKNET_MAGIC = bytes.fromhex("00ffff00fefefefefdfdfdfd12345678")


@dataclass(frozen=True)
class ServerInfo:
    guid: str
    protocol: int
    version: str
    name: str


def _fixed_cstr(text: str, size: int) -> bytes:
    raw = text.encode("utf-8")[: size - 1]
    return raw + b"\x00" * (size - len(raw))


def build_advertise_data(
    *,
    host_nsa_id: int,
    host_name: str,
    world_name: str,
    game_version: str,
    raknet_guid: str,
    port: int = 19132,
    protocol_version: int = 2225,
    game_type: int = 1,
    max_players: int = MC_MAX_PARTICIPANTS,
    current_players: int = 1,
    member_nsa_ids: list[int] | None = None,
) -> bytes:
    """Build the 240-byte (0xF0) LDN advertiseData payload parsed by Minecraft."""
    members = list(member_nsa_ids) if member_nsa_ids is not None else [host_nsa_id]
    members = (members[:8] + [0] * 8)[:8]

    buf = bytearray()
    buf += struct.pack("<HHI", 0, protocol_version & 0xFFFF, 0)
    buf += struct.pack("<Q", host_nsa_id)
    buf += _fixed_cstr(host_name, 0x20)
    buf += _fixed_cstr(world_name, 0x40)
    buf += _fixed_cstr(game_version, 0x0C)
    buf += _fixed_cstr(raknet_guid, 0x20)
    buf += struct.pack("<HH", port & 0xFFFF, game_type & 0xFFFF)
    buf += _fixed_cstr(game_version, 0x0C)
    buf += struct.pack("<HH", max_players & 0xFFFF, current_players & 0xFFFF)
    for mid in members:
        buf += struct.pack("<Q", mid)

    if len(buf) != 0xF0:
        raise ValueError(f"Expected 240-byte advertiseData, got {len(buf)}")
    return bytes(buf)


def query_raknet_pong(
    host: str = "127.0.0.1",
    port: int = 19132,
    timeout: float = 3.0,
    fallback_protocol: int = 2225,
    fallback_version: str = "1.26.62",
    fallback_name: str = "BedrockLDN World",
) -> ServerInfo:
    """Ping a local Bedrock server via RakNet (0x01) to read its live GUID and version."""
    deadline = time.monotonic() + timeout
    bare_guid: str | None = None
    while time.monotonic() < deadline:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(0.5)
        try:
            ping = (
                b"\x01"
                + struct.pack(">Q", int(time.time() * 1000))
                + RAKNET_MAGIC
                + struct.pack(">Q", 0x1122334455667788)
            )
            sock.sendto(ping, (host, port))
            data, _ = sock.recvfrom(2048)
            if len(data) >= 33 and data[0] == 0x1C:
                guid = str(struct.unpack_from(">Q", data, 9)[0])
                if len(data) >= 35:
                    motd_len = struct.unpack_from(">H", data, 33)[0]
                    parts = data[35 : 35 + motd_len].decode("utf-8", errors="replace").split(";")
                    if len(parts) >= 4 and parts[0] == "MCPE":
                        return ServerInfo(
                            guid=guid,
                            protocol=int(parts[2]),
                            version=parts[3],
                            name=parts[1],
                        )
                # Imported Switch/client worlds with LANBroadcast=0 return a 33-byte pong without MOTD
                bare_guid = guid
                break
        except (OSError, ValueError):
            pass
        finally:
            sock.close()
        time.sleep(0.25)

    if bare_guid is not None:
        return ServerInfo(
            guid=bare_guid,
            protocol=fallback_protocol,
            version=fallback_version,
            name=fallback_name,
        )

    raise RuntimeError(
        f"No RakNet pong from {host}:{port} (check that transport=raknet and enable-lan-visibility=true)"
    )
