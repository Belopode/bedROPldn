"""Command-line interface for BedrockLDN."""

from __future__ import annotations

import argparse
import logging
import signal
import sys
from pathlib import Path

import trio

from .bds import DEFAULT_BDS_VERSION
from .host import HostConfig, NetworkFactory, run_host
from .protocol import MC_MAX_PARTICIPANTS


def parse_nsa_id(raw: str) -> int:
    """Parse a 64-bit Nintendo NetworkServiceAccountId hex string."""
    clean = raw.strip().lower().removeprefix("0x")
    if not (1 <= len(clean) <= 16) or any(c not in "0123456789abcdef" for c in clean):
        raise argparse.ArgumentTypeError(
            f"Invalid NSA ID {raw!r}: expected 1-16 hex digits (e.g. 0123456789abcdef)"
        )
    value = int(clean, 16)
    if value == 0:
        raise argparse.ArgumentTypeError("NSA ID cannot be 0")
    return value


def build_parser(*, require_nsa_id: bool = True) -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="bedrock-ldn",
        description="Host a Minecraft Bedrock Dedicated Server over Nintendo Switch LDN.",
    )
    p.add_argument(
        "--nsa-id",
        type=parse_nsa_id,
        required=require_nsa_id,
        help="Friend's 64-bit hex NSA ID (e.g. 0123456789abcdef)",
    )
    p.add_argument(
        "--keys",
        type=Path,
        default=Path("switch/prod.keys"),
        help="Path to Switch prod.keys (default: switch/prod.keys)",
    )
    p.add_argument("--phy", default="phy0", help="Linux Wi-Fi phy (default: phy0)")
    p.add_argument("--channel", type=int, default=6, choices=[1, 6, 11], help="LDN channel (default: 6)")
    p.add_argument(
        "--protocol",
        type=int,
        default=3,
        choices=[1, 3],
        help="LDN protocol: 3=Switch 2 (default), 1=Switch 1",
    )
    p.add_argument("--ifname", default="ldn", help="Monitor interface name (default: ldn)")
    p.add_argument("--ifname-active", default="ldn-ack", help="Active monitor interface name (default: ldn-ack)")
    p.add_argument("--ifname-tap", default="ldn-tap", help="TAP interface name (default: ldn-tap)")
    p.add_argument("--max-players", type=int, default=MC_MAX_PARTICIPANTS, choices=range(1, 9), metavar="1-8")
    p.add_argument("--host-name", default="BedrockLDN", help="Display name shown in Friends tab")
    p.add_argument("--world", default="BedrockLDN World", help="World name shown in Friends tab")
    p.add_argument("--port", type=int, default=19132, help="Bedrock UDP port (default: 19132)")
    p.add_argument("--server-dir", type=Path, default=Path("server"), help="BDS directory (default: ./server)")
    p.add_argument("--save-dir", type=Path, default=Path("save"), help="World save directory (default: ./save)")
    p.add_argument(
        "--bds-version",
        default=DEFAULT_BDS_VERSION,
        help=f"Linux BDS version to download (default: {DEFAULT_BDS_VERSION}, or 'latest')",
    )
    p.add_argument("--bds-url", default=None, help="Override Linux BDS zip download URL")
    p.add_argument("--no-server", action="store_true", help="Attach to an already-running Bedrock server")
    p.add_argument("-v", "--verbose", action="store_true", help="Enable verbose debug logging")
    return p


def config_from_args(args: argparse.Namespace) -> HostConfig:
    return HostConfig(
        nsa_id=args.nsa_id,
        keys_path=args.keys,
        phy=args.phy,
        ifname=args.ifname,
        ifname_active=args.ifname_active,
        ifname_tap=args.ifname_tap,
        channel=args.channel,
        protocol=args.protocol,
        max_participants=args.max_players,
        host_name=args.host_name,
        world_name=args.world,
        port=args.port,
        server_dir=args.server_dir,
        save_dir=args.save_dir,
        bds_version=args.bds_version,
        bds_url=args.bds_url,
        no_server=args.no_server,
        verbose=args.verbose,
    )


def configure_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )
    if not verbose:
        logging.getLogger("ldn").setLevel(logging.WARNING)


def _iter_leaf_exceptions(exc: BaseException):
    if isinstance(exc, BaseExceptionGroup):
        for sub in exc.exceptions:
            yield from _iter_leaf_exceptions(sub)
    else:
        yield exc


def run_cli(
    argv: list[str] | None = None,
    *,
    network_factory: NetworkFactory | None = None,
) -> None:
    args = build_parser().parse_args(argv)
    configure_logging(args.verbose)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))

    try:
        trio.run(lambda: run_host(config_from_args(args), network_factory=network_factory))
    except KeyboardInterrupt:
        pass
    except BaseExceptionGroup as group:
        log = logging.getLogger("bedrock_ldn")
        for sub in _iter_leaf_exceptions(group):
            log.error("%s: %s", type(sub).__name__, sub, exc_info=args.verbose)
        sys.exit(1)
    except Exception as exc:
        logging.getLogger("bedrock_ldn").error("%s: %s", type(exc).__name__, exc, exc_info=args.verbose)
        sys.exit(1)


def main() -> None:
    run_cli()
