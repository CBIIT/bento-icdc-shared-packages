"""Read the reference-bearing portion of BAM and VCF headers over HTTP(S)."""

from gzip import GzipFile
from io import BufferedReader
from urllib.request import Request, urlopen

MAX_HEADER_BYTES = 32 * 1024 * 1024


def read_remote_header(url, read_header):
    request = Request(url, headers={"Accept-Encoding": "identity"})
    with urlopen(request, timeout=30) as response, BufferedReader(response) as raw:
        if raw.peek(2).startswith(b"\x1f\x8b"):
            # BGZF is a series of gzip members. Only consume the header prefix.
            with GzipFile(fileobj=raw) as stream:
                return read_header(stream)
        return read_header(raw)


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
