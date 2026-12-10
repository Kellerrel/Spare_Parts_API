import argparse
import csv
import json
import math
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


PAGE_SIZE_DEFAULT = 50
PAGE_SIZE_MAX = 500
FIELDS = (
    "sn",
    "name",
    "stock_1",
    "stock_2",
    "stock_3",
    "stock_4",
    "stock_5",
    "price",
    "brand",
    "price_VAT",
)
NUMERIC_FIELDS = {
    "stock_1",
    "stock_2",
    "stock_3",
    "stock_4",
    "stock_5",
    "price",
    "price_VAT",
}


def parse_number(value, path, line_number, column):
    try:
        number = float(value.replace(",", "."))
    except ValueError as exc:
        raise ValueError(
            "{}:{}: column {} is not a number: {!r}".format(
                path, line_number, column, value
            )
        ) from exc
    if not math.isfinite(number):
        raise ValueError(
            "{}:{}: column {} must be a finite number".format(
                path, line_number, column
            )
        )
    return int(number) if number.is_integer() else number


def decode_field(value):
    raw_value = value.encode("latin-1")
    decoded = []
    index = 0
    while index < len(raw_value):
        byte = raw_value[index]
        if 0xC2 <= byte <= 0xF4:
            if byte <= 0xDF:
                width = 2
            elif byte <= 0xEF:
                width = 3
            else:
                width = 4
            sequence = raw_value[index : index + width]
            if len(sequence) == width:
                has_undefined_legacy_byte = False
                for sequence_byte in sequence:
                    try:
                        bytes((sequence_byte,)).decode("cp1257")
                    except UnicodeDecodeError:
                        has_undefined_legacy_byte = True
                        break
                if has_undefined_legacy_byte:
                    try:
                        decoded.append(sequence.decode("utf-8"))
                        index += width
                        continue
                    except UnicodeDecodeError:
                        pass

        try:
            decoded.append(bytes((byte,)).decode("cp1257"))
        except UnicodeDecodeError:
            decoded.append(bytes((byte,)).decode("cp850"))
        index += 1
    return "".join(decoded)


def load_parts(path):
    parts = []
    with path.open("r", encoding="latin-1", newline="") as data_file:
        reader = csv.reader(data_file, delimiter="\t")
        for line_number, row in enumerate(reader, start=1):
            if len(row) != 11:
                raise ValueError(
                    "{}:{}: expected 11 columns, found {}".format(
                        path, line_number, len(row)
                    )
                )
            row = [
                decode_field(value)
                if any(ord(character) > 127 for character in value)
                else value
                for value in row
            ]

            parts.append(
                {
                    "sn": row[0],
                    "name": row[1].strip(),
                    "stock_1": parse_number(row[2], path, line_number, 3),
                    "stock_2": parse_number(row[3], path, line_number, 4),
                    "stock_3": parse_number(row[4], path, line_number, 5),
                    "stock_4": parse_number(row[5], path, line_number, 6),
                    "stock_5": parse_number(row[6], path, line_number, 7),
                    "price": parse_number(row[8], path, line_number, 9),
                    "brand": row[9].strip(),
                    "price_VAT": parse_number(row[10], path, line_number, 11),
                }
            )
    return parts


def parse_positive_integer(value, name):
    try:
        number = int(value)
    except ValueError as exc:
        raise ValueError("{} must be a positive integer".format(name)) from exc
    if number < 1:
        raise ValueError("{} must be a positive integer".format(name))
    return number


class SparePartsHandler(BaseHTTPRequestHandler):
    parts = []

    def do_GET(self):
        request = urlsplit(self.path)
        if request.path not in ("/spare-parts", "/spare-parts/"):
            self.send_json(404, {"error": "Endpoint not found"})
            return

        try:
            params = parse_qs(request.query, keep_blank_values=True)
            page = parse_positive_integer(
                self.single_parameter(params, "page", "1"), "page"
            )
            page_size = parse_positive_integer(
                self.single_parameter(params, "page_size", str(PAGE_SIZE_DEFAULT)),
                "page_size",
            )
            if page_size > PAGE_SIZE_MAX:
                raise ValueError(
                    "page_size must not exceed {}".format(PAGE_SIZE_MAX)
                )

            name = self.single_parameter(params, "name", "").casefold() #võtab suured ja väiksed tähed ära, teeb ühesuuruseks (casefold).
            sn = self.single_parameter(params, "sn", "").casefold()
            sort = self.single_parameter(params, "sort", "")
            descending = sort.startswith("-")
            sort_field = sort[1:] if descending else sort
            if sort and sort_field not in FIELDS:
                raise ValueError(
                    "sort must be one of: {}".format(", ".join(FIELDS))
                )
        except ValueError as exc:
            self.send_json(400, {"error": str(exc)})
            return

        matching = [
            part
            for part in self.parts
            if (not name or name in part["name"].casefold())
            and (not sn or sn == part["sn"].casefold())
        ]
        if sort:
            if sort_field in NUMERIC_FIELDS:
                matching.sort(key=lambda part: part[sort_field], reverse=descending)
            else:
                matching.sort(
                    key=lambda part: part[sort_field].casefold(),
                    reverse=descending,
                )

        total = len(matching)
        start = (page - 1) * page_size
        response = {
            "page": page,
            "page_size": page_size,
            "total": total,
            "total_pages": math.ceil(total / page_size),
            "items": matching[start : start + page_size],
        }
        self.send_json(200, response)

    @staticmethod
    def single_parameter(params, name, default):
        values = params.get(name, [])
        if len(values) > 1:
            raise ValueError("{} may only be specified once".format(name))
        return values[0] if values else default

    def send_json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main():
    parser = argparse.ArgumentParser(description="Spare parts HTTP API")  
    parser.add_argument(
        "--data",
        type=Path,
        default=Path(__file__).with_name("LE.txt"),
        help="path to the tab-separated LE.txt data file",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=3300)
    args = parser.parse_args()

    try:
        SparePartsHandler.parts = load_parts(args.data)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    server = ThreadingHTTPServer((args.host, args.port), SparePartsHandler)
    print(
        "Loaded {} spare parts; serving http://{}:{}/spare-parts".format(
            len(SparePartsHandler.parts), args.host, args.port
        )
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping server")
    finally:
        server.server_close()


if __name__ == "__main__": 
    main()
