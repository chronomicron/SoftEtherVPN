"""VPN Gate server model, parsing, and fetch helpers."""

from __future__ import annotations

import csv
import ipaddress
import io
import re
import urllib.request
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any

CSV_URL = "https://www.vpngate.net/api/iphone/"
VPNGATE_PAGE_URL = "https://www.vpngate.net/en/"


def _integer(value: str | None) -> int:
    try:
        return int(float((value or "").strip()))
    except (TypeError, ValueError, OverflowError):
        return 0


@dataclass(frozen=True)
class Server:
    hostname: str
    ip: str
    country: str
    country_code: str
    score: int = 0
    ping_ms: int = 0
    speed_bps: int = 0
    sessions: int = 0
    uptime_ms: int = 0
    total_users: int = 0
    total_traffic: int = 0
    log_type: str = ""
    operator: str = ""
    message: str = ""
    softether_tcp_port: int = 0

    @property
    def key(self) -> str:
        return "|".join(
            (
                self.country_code.casefold(),
                self.hostname.casefold(),
                self.ip.casefold(),
            )
        )

    @classmethod
    def from_row(cls, row: dict[str, str]) -> Server | None:
        hostname = (row.get("HostName") or "").strip()
        ip = (row.get("IP") or "").strip()
        country = (row.get("CountryLong") or "Unknown").strip() or "Unknown"
        country_code = (row.get("CountryShort") or "").strip().upper()
        if not hostname and not ip:
            return None
        return cls(
            hostname=hostname or ip,
            ip=ip,
            country=country,
            country_code=country_code,
            score=_integer(row.get("Score")),
            ping_ms=_integer(row.get("Ping")),
            speed_bps=_integer(row.get("Speed")),
            sessions=_integer(row.get("NumVpnSessions")),
            uptime_ms=_integer(row.get("Uptime")),
            total_users=_integer(row.get("TotalUsers")),
            total_traffic=_integer(row.get("TotalTraffic")),
            log_type=(row.get("LogType") or "").strip(),
            operator=(row.get("Operator") or "").strip(),
            message=(row.get("Message") or "").strip(),
            softether_tcp_port=_integer(row.get("SETcpPort")),
        )

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> Server | None:
        try:
            return cls(
                hostname=str(value.get("hostname", "")),
                ip=str(value.get("ip", "")),
                country=str(value.get("country", "Unknown")),
                country_code=str(value.get("country_code", "")),
                score=int(value.get("score", 0)),
                ping_ms=int(value.get("ping_ms", 0)),
                speed_bps=int(value.get("speed_bps", 0)),
                sessions=int(value.get("sessions", 0)),
                uptime_ms=int(value.get("uptime_ms", 0)),
                total_users=int(value.get("total_users", 0)),
                total_traffic=int(value.get("total_traffic", 0)),
                log_type=str(value.get("log_type", "")),
                operator=str(value.get("operator", "")),
                message=str(value.get("message", "")),
                softether_tcp_port=int(value.get("softether_tcp_port", 0)),
            )
        except (TypeError, ValueError):
            return None


def parse_vpngate_csv(text: str) -> list[Server]:
    """Parse VPN Gate's preamble, commented header, and CSV records."""
    reader = csv.reader(io.StringIO(text, newline=""))
    headers: list[str] | None = None
    servers: dict[str, Server] = {}

    for cells in reader:
        if not cells:
            continue
        if headers is None:
            first = cells[0].strip().lstrip("\ufeff")
            if first.startswith("#HostName"):
                headers = [cell.strip() for cell in cells]
                headers[0] = headers[0].lstrip("#").strip()
            continue

        if len(cells) < len(headers):
            cells = cells + [""] * (len(headers) - len(cells))
        row = {header: cells[index].strip() for index, header in enumerate(headers)}
        server = Server.from_row(row)
        if server is not None:
            servers[server.key] = server

    if headers is None:
        raise ValueError("The response did not contain the expected VPN Gate CSV header.")
    if not servers:
        raise ValueError("The VPN Gate response contained no usable server entries.")
    return list(servers.values())


class _VPNGateTableParser(HTMLParser):
    """Collect table rows/cells from VPN Gate's public HTML server list."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[str]] = []
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.casefold()
        if tag == "tr" and self._row is None:
            self._row = []
        elif tag in {"td", "th"} and self._row is not None and self._cell is None:
            self._cell = []
        elif tag == "br" and self._cell is not None:
            self._cell.append(" ")

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.casefold()
        if tag in {"td", "th"} and self._cell is not None and self._row is not None:
            self._row.append(" ".join(" ".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if self._cell is not None:
                self._row.append(" ".join(" ".join(self._cell).split()))
                self._cell = None
            if self._row:
                self.rows.append(self._row)
            self._row = None


def parse_vpngate_softether_ports(html: str) -> dict[str, int]:
    """Map relay IPv4 addresses to the SoftEther TCP port shown on VPN Gate."""
    parser = _VPNGateTableParser()
    parser.feed(html)
    port_by_ip: dict[str, int] = {}
    ip_pattern = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
    port_pattern = re.compile(r"\bTCP\s*:\s*(\d{1,5})\b", re.IGNORECASE)
    for cells in parser.rows:
        ip_cell_index = next(
            (index for index, cell in enumerate(cells) if ip_pattern.search(cell)),
            None,
        )
        if ip_cell_index is None:
            continue
        ip_match = ip_pattern.search(cells[ip_cell_index])
        if ip_match is None:
            continue
        ip = ip_match.group(0)
        try:
            ip = str(ipaddress.IPv4Address(ip))
        except ValueError:
            continue
        ssl_index = next(
            (
                index
                for index, cell in enumerate(cells)
                if "ssl-vpn" in cell.casefold() or "ssl vpn" in cell.casefold()
            ),
            None,
        )
        start_index = ssl_index if ssl_index is not None else ip_cell_index + 1
        searchable_cells = cells[start_index : min(len(cells), start_index + 3)]
        port_match = next(
            (match for cell in searchable_cells if (match := port_pattern.search(cell))),
            None,
        )
        if port_match is None and ssl_index is not None:
            port_match = next(
                (
                    match
                    for cell in cells[ip_cell_index + 1 :]
                    if (match := port_pattern.search(cell))
                ),
                None,
            )
        if port_match is None:
            continue
        port = int(port_match.group(1))
        if 1 <= port <= 65535:
            port_by_ip[ip] = port
    return port_by_ip


def fetch_catalog(url: str = CSV_URL) -> list[Server]:
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "SoftEther-Linux-Client-GUI-Preview/0.1",
            "Accept": "text/csv,text/plain,*/*",
        },
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        raw = response.read()
    text = raw.decode("utf-8-sig", errors="replace")
    return parse_vpngate_csv(text)


def fetch_softether_ports(url: str = VPNGATE_PAGE_URL) -> dict[str, int]:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "SoftEther-Linux-Client-GUI-Preview/0.1", "Accept": "text/html,*/*"},
    )
    with urllib.request.urlopen(request, timeout=12) as response:
        raw = response.read()
    return parse_vpngate_softether_ports(raw.decode("utf-8", errors="replace"))
