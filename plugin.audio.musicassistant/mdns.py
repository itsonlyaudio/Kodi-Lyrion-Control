import random
import select
import socket
import struct
import time

MDNS_ADDRESS = "224.0.0.251"
MDNS_PORT = 5353
TYPE_PTR = 12
TYPE_SRV = 33
TYPE_TXT = 16
TYPE_A = 1


def _encode_name(name):
    encoded = b""
    for label in name.rstrip(".").split("."):
        raw = label.encode("utf-8")
        encoded += bytes([len(raw)]) + raw
    return encoded + b"\x00"


def _build_query(service):
    header = struct.pack(">HHHHHH", random.randint(0, 0xFFFF), 0, 1, 0, 0, 0)
    return header + _encode_name(service) + struct.pack(">HH", TYPE_PTR, 1)


def _read_name(data, offset):
    labels = []
    end = None
    while True:
        length = data[offset]
        if length & 0xC0 == 0xC0:
            if end is None:
                end = offset + 2
            offset = struct.unpack(">H", data[offset:offset + 2])[0] & 0x3FFF
            continue
        if length == 0:
            offset += 1
            break
        labels.append(data[offset + 1:offset + 1 + length].decode("utf-8", "replace"))
        offset += 1 + length
    return ".".join(labels), end if end is not None else offset


def _parse_records(data):
    if len(data) < 12:
        return []
    questions, answers, authorities, additionals = struct.unpack(">HHHH", data[4:12])
    offset = 12
    for _ in range(questions):
        _, offset = _read_name(data, offset)
        offset += 4
    records = []
    for _ in range(answers + authorities + additionals):
        name, offset = _read_name(data, offset)
        rtype, _, _, length = struct.unpack(">HHIH", data[offset:offset + 10])
        offset += 10
        start = offset
        offset += length
        if rtype == TYPE_PTR:
            target, _ = _read_name(data, start)
            records.append(("PTR", name, target))
        elif rtype == TYPE_SRV:
            port = struct.unpack(">H", data[start + 4:start + 6])[0]
            target, _ = _read_name(data, start + 6)
            records.append(("SRV", name, (target, port)))
        elif rtype == TYPE_TXT:
            strings, position = [], start
            while position < offset:
                size = data[position]
                strings.append(data[position + 1:position + 1 + size].decode("utf-8", "replace"))
                position += 1 + size
            records.append(("TXT", name, strings))
        elif rtype == TYPE_A and length == 4:
            records.append(("A", name, socket.inet_ntoa(data[start:offset])))
    return records


def browse(service, timeout=3.0):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, "SO_REUSEPORT"):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        sock.bind(("", MDNS_PORT))
        membership = struct.pack("4s4s", socket.inet_aton(MDNS_ADDRESS), socket.inet_aton("0.0.0.0"))
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, membership)
        sock.sendto(_build_query(service), (MDNS_ADDRESS, MDNS_PORT))
        instances = {}
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            ready, _, _ = select.select([sock], [], [], remaining)
            if not ready:
                continue
            records = _parse_records(sock.recvfrom(9000)[0])
            for kind, name, value in records:
                if kind == "PTR" and name == service:
                    instances.setdefault(value, {})
            for kind, name, value in records:
                if name not in instances:
                    continue
                if kind == "SRV":
                    instances[name]["srv"] = value
                elif kind == "TXT":
                    instances[name]["txt"] = value
            for kind, name, value in records:
                if kind != "A":
                    continue
                for info in instances.values():
                    if info.get("srv") and info["srv"][0] == name:
                        info["ip"] = value
    except OSError:
        return []
    finally:
        sock.close()
    servers = []
    for instance, info in instances.items():
        if "srv" not in info:
            continue
        target, port = info["srv"]
        servers.append({
            "name": instance,
            "host": info.get("ip", target),
            "port": port,
            "txt": info.get("txt", []),
        })
    return servers
