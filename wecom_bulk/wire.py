"""Strict Boost clipboard framing and protobuf wire reader. No decryption."""
from dataclasses import dataclass
import re


@dataclass
class Field:
    number: int
    wire: int
    value: int | bytes


def varint(data, offset):
    value = 0
    for index in range(10):
        if offset >= len(data):
            raise ValueError("Truncated varint")
        byte = data[offset]
        offset += 1
        if index == 9 and byte > 1:
            raise ValueError("Varint exceeds uint64")
        value |= (byte & 127) << (7 * index)
        if not byte & 128:
            return value, offset
    raise ValueError("Invalid varint")


def fields(data: bytes) -> list[Field]:
    if len(data) > 64 * 1024 * 1024:
        raise ValueError("Message exceeds local probe limit")
    output, offset = [], 0
    while offset < len(data):
        key, offset = varint(data, offset)
        number, wire = key >> 3, key & 7
        if not 0 < number < (1 << 29):
            raise ValueError("Invalid field number")
        if wire == 0:
            value, offset = varint(data, offset)
        elif wire in (1, 2, 5):
            if wire == 2:
                length, offset = varint(data, offset)
            else:
                length = 8 if wire == 1 else 4
            if length > len(data) - offset:
                raise ValueError("Truncated field")
            value = data[offset:offset + length]
            offset += length
        else:
            raise ValueError("Unsupported wire type")
        output.append(Field(number, wire, value))
        if len(output) > 100000:
            raise ValueError("Too many fields")
    return output


def clipboard_messages(data: bytes) -> list[bytes]:
    header = re.match(rb"\A22 serialization::archive (\d+) 0 0 (\d+) 0 ", data)
    if not header:
        raise ValueError("Unrecognized WeWork clipboard framing")
    count = int(header[2])
    if not 1 <= count <= 10000:
        raise ValueError("Invalid clipboard item count")
    offset, result = header.end(), []
    for _ in range(count):
        match = re.match(rb" ?(\d{1,9}) ", data[offset:offset + 13])
        if not match:
            raise ValueError("Missing clipboard message length")
        length = int(match[1])
        offset += match.end()
        if length > len(data) - offset:
            raise ValueError("Truncated clipboard item")
        result.append(data[offset:offset + length])
        offset += length
    if data[offset:].strip(b"\r\n \x00"):
        raise ValueError("Unexpected clipboard trailer")
    return result


def text(data):
    try:
        value = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return value if all(char.isprintable() or char in "\r\n\t" for char in value) else None


def tree(data, depth=0, path="root"):
    result = []
    for field in fields(data):
        item = {"field": field.number, "wire": field.wire, "path": path + "." + str(field.number)}
        if isinstance(field.value, int):
            item["value"] = field.value
        else:
            item["length"] = len(field.value)
            value = text(field.value)
            if value is not None:
                item["text"] = value
            elif depth < 24:
                try:
                    item["children"] = tree(field.value, depth + 1, item["path"])
                except ValueError:
                    item["hex"] = field.value.hex()
            else:
                item["limit_reached"] = True
        result.append(item)
    return result
