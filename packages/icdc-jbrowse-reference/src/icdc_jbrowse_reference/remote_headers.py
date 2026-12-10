"""Read BAM/VCF headers and the first viewable record over HTTP(S)."""

from gzip import GzipFile
from io import BufferedReader
from urllib.request import Request, urlopen

MAX_HEADER_BYTES = 32 * 1024 * 1024
MAX_RECORD_BYTES = 32 * 1024 * 1024


def read_remote_header(url, read_header):
    request = Request(url, headers={"Accept-Encoding": "identity"})
    with urlopen(request, timeout=30) as response, BufferedReader(response) as raw:
        return read_header_stream(raw, read_header)


def read_header_stream(raw, reader):
    if raw.peek(2).startswith(b"\x1f\x8b"):
        # BGZF is a series of gzip members; stop after the requested metadata.
        with GzipFile(fileobj=raw) as stream:
            return reader(stream)
    return reader(raw)


def read_bam_header(stream):
    if stream.read(4) != b"BAM\x01":
        raise ValueError("Expected a BAM header")
    encoded_length = stream.read(4)
    if len(encoded_length) != 4:
        raise ValueError("Truncated BAM header length")
    length = int.from_bytes(encoded_length, "little", signed=True)
    if not 0 <= length <= MAX_HEADER_BYTES:
        raise ValueError("Invalid BAM header length or header exceeds 32 MiB")
    header = stream.read(length)
    if len(header) != length:
        raise ValueError("Truncated BAM header")

    records = {"SQ": [], "PG": [], "CO": []}
    for line in header.rstrip(b"\0").decode("utf-8").splitlines():
        tag, _, fields = line.partition("\t")
        if tag == "@CO":
            records["CO"].append(fields)
        elif tag in ("@SQ", "@PG"):
            record = {}
            for field in fields.split("\t"):
                key, separator, value = field.partition(":")
                if separator:
                    record[key] = value
            records[tag[1:]].append(record)
    return records


def read_vcf_header(stream):
    first_line = stream.readline(MAX_HEADER_BYTES + 1)
    if not first_line.startswith(b"##fileformat=VCFv"):
        raise ValueError("Expected a VCF header")
    remaining = MAX_HEADER_BYTES - len(first_line)
    lines = []
    while remaining >= 0:
        line = stream.readline(remaining + 1)
        remaining -= len(line)
        if remaining < 0:
            break
        if line.startswith(b"#CHROM\t"):
            return b"".join(lines).decode("utf-8")
        if not line.startswith(b"##"):
            raise ValueError("VCF header is missing the #CHROM line")
        if line.startswith((b"##reference=", b"##contig=<")):
            lines.append(line)
    raise ValueError("VCF header exceeds 32 MiB")


def _read_exact(stream, length):
    value = stream.read(length)
    if len(value) != length:
        raise ValueError("Truncated BAM data")
    return value


def read_bam_metadata(stream):
    header = read_bam_header(stream)
    reference_count = int.from_bytes(_read_exact(stream, 4), "little", signed=True)
    if not 0 <= reference_count <= MAX_HEADER_BYTES // 9:
        raise ValueError("Invalid BAM reference count")
    references = []
    remaining = MAX_HEADER_BYTES
    for _ in range(reference_count):
        length = int.from_bytes(_read_exact(stream, 4), "little", signed=True)
        if not 1 < length <= remaining - 8:
            raise ValueError("Invalid BAM reference name length or dictionary exceeds 32 MiB")
        name = _read_exact(stream, length)
        size = int.from_bytes(_read_exact(stream, 4), "little", signed=True)
        if name[-1] != 0 or size <= 0:
            raise ValueError("Invalid BAM reference dictionary")
        references.append(name[:-1].decode("utf-8"))
        remaining -= length + 8

    remaining = MAX_RECORD_BYTES
    while remaining >= 4:
        encoded_size = stream.read(4)
        if not encoded_size:
            return header, None
        if len(encoded_size) != 4:
            raise ValueError("Truncated BAM record size")
        size = int.from_bytes(encoded_size, "little", signed=True)
        if not 32 <= size <= remaining - 4:
            raise ValueError("Invalid BAM record size or scan exceeds 32 MiB")
        record = _read_exact(stream, size)
        remaining -= size + 4
        reference = int.from_bytes(record[:4], "little", signed=True)
        start = int.from_bytes(record[4:8], "little", signed=True)
        flags = int.from_bytes(record[12:16], "little")
        if flags >> 16 & 4:
            continue
        if not 0 <= reference < len(references) or start < 0:
            raise ValueError("Invalid mapped BAM location")
        cigar_start = 32 + record[8]
        cigar_end = cigar_start + (flags & 0xFFFF) * 4
        if cigar_end > len(record):
            raise ValueError("Truncated BAM CIGAR")
        span = 0
        for offset in range(cigar_start, cigar_end, 4):
            operation = int.from_bytes(record[offset:offset + 4], "little")
            if operation & 0xF > 8:
                raise ValueError("Invalid BAM CIGAR operation")
            if operation & 0xF in (0, 2, 3, 7, 8):
                span += operation >> 4
        return header, f"{references[reference]}:{start + 1}..{start + max(span, 1)}"
    raise ValueError("BAM record scan exceeds 32 MiB")


def read_vcf_metadata(stream):
    header = read_vcf_header(stream)
    line = stream.readline(MAX_RECORD_BYTES + 1)
    if not line:
        return header, None
    if len(line) > MAX_RECORD_BYTES:
        raise ValueError("VCF record exceeds 32 MiB")
    fields = line.decode("utf-8").rstrip("\r\n").split("\t")
    if len(fields) < 8 or not fields[0] or fields[0] == "." or fields[3] in ("", "."):
        raise ValueError("Invalid VCF record")
    start = int(fields[1])
    if start < 1:
        raise ValueError("Invalid VCF position")
    return header, f"{fields[0]}:{start}..{start + len(fields[3]) - 1}"
