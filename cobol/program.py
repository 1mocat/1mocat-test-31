#!/usr/bin/env python3
"""Reimplementation of src/program.cbl (BOOKFORUM) for GnuCOBOL 3.

Run from anywhere; data paths are resolved next to this script, which is the
cobol/ directory the original program uses as its working directory:

    src/INPUT.DAT
    data/ACCOUNTS.DAT
    data/BOOKS.DAT
    data/TRANSACTIONS.DAT

Record files are ORGANIZATION SEQUENTIAL (fixed-length records, no delimiters).
A short final record is still processed: the unread tail of the record buffer
keeps its previous bytes (initially NUL). REWRITE is legal only after a
full-length read, and only once; a second REWRITE, or a REWRITE after a short
read, is a fatal file-status 43 and stops the run after whatever was already
written. Numeric DISPLAY fields follow GnuCOBOL's decimal alignment on MOVE
and its low-nibble / (byte - '0') conversion on arithmetic.
"""

from __future__ import annotations

import sys
from pathlib import Path

ACCOUNT_LEN = 34
BOOK_LEN = 28
TRANS_LEN = 22
INPUT_LEN = 22
BALANCE_LEN = 10
WS_AMOUNT_LEN = 12

_MASK64 = (1 << 64) - 1


class FileError(Exception):
    """Fatal file status. GnuCOBOL aborts the run; earlier writes stay."""


def parse_display(data: bytes) -> int:
    """Integer mantissa of a USAGE DISPLAY numeric, before applying scale.

    Mirrors libcob cob_decimal_set_display for an unsigned field: a leading
    0xFF is 10**length, a leading NUL is -(10**length), other leading bytes
    whose low nibble is 0 are skipped, and each remaining byte contributes
    (byte - ord('0')) accumulated in a uint64.
    """
    if not data:
        return 0
    first = data[0]
    if first == 0xFF:
        return 10 ** len(data)
    if first == 0x00:
        return -(10 ** len(data))

    size = len(data)
    index = 0
    while size > 1 and (data[index] & 0x0F) == 0:
        size -= 1
        index += 1

    value = 0
    while size:
        if value:
            value = (value * 10) & _MASK64
        value = (value + (data[index] - 48)) & _MASK64
        index += 1
        size -= 1
    return value


def store_display(value: int, width: int) -> bytes:
    """Store an integer into an unsigned PIC 9 field of `width` digits.

    The sign is dropped. Values that do not fit keep the low-order digits.
    """
    if value == 0:
        return b"0" * width
    text = str(abs(value))
    if len(text) > width:
        text = text[-width:]
    else:
        text = text.zfill(width)
    return text.encode("ascii")


def move_display(src: bytes, src_scale: int, dst_size: int, dst_scale: int) -> bytes:
    """MOVE between USAGE DISPLAY numerics (libcob store_common_region).

    Digits are aligned on the implied decimal point. Spaces and NULs become
    '0'; every other byte is copied unchanged. Digits that fall outside the
    destination are truncated, and unfilled digits stay '0'.
    """
    dst = bytearray(b"0" * dst_size)
    lf1 = -src_scale
    lf2 = -dst_scale
    hf1 = len(src) + lf1
    hf2 = dst_size + lf2
    lcf = lf1 if lf1 > lf2 else lf2
    gcf = hf1 if hf1 < hf2 else hf2
    if gcf > lcf:
        csize = gcf - lcf
        src_off = hf1 - gcf
        dst_off = hf2 - gcf
        for i in range(csize):
            byte = src[src_off + i]
            if byte in (0x20, 0x00):
                dst[dst_off + i] = 0x30
            else:
                dst[dst_off + i] = byte
    return bytes(dst)


def _trunc_div(numerator: int, denominator: int) -> int:
    """Integer division toward zero (mpz_tdiv_q)."""
    if numerator >= 0:
        return numerator // denominator
    return -((-numerator) // denominator)


def apply_amount(balance: bytes, ws_amount: bytes, operation: str) -> bytes:
    """ADD or SUBTRACT WS-AMOUNT (PIC 9(10)V99) from a PIC 9(10) balance.

    Fractional digits are truncated, not rounded. A negative result is stored
    as its absolute value because the balance picture is unsigned.
    """
    balance_mantissa = parse_display(balance)  # scale 0
    amount_mantissa = parse_display(ws_amount)  # scale 2
    aligned = balance_mantissa * 100
    if operation == "sub":
        result = aligned - amount_mantissa
    else:
        result = aligned + amount_mantissa
    return store_display(_trunc_div(result, 100), BALANCE_LEN)


def _records(data: bytearray | bytes, rec_size: int):
    """Yield (buffer, full_record, position_after_read) for a sequential file.

    The same buffer object is reused. A short trailing read overlays the front
    of that buffer and stops; the tail is whatever the previous read left.
    """
    buf = bytearray(rec_size)
    pos = 0
    limit = len(data)
    while pos < limit:
        take = rec_size if pos + rec_size <= limit else limit - pos
        buf[:take] = data[pos : pos + take]
        pos += take
        full = take == rec_size
        yield buf, full, pos
        if not full:
            break


def _rewrite(data: bytearray, buf: bytearray, pos: int, rec_size: int, full_read: bool) -> bool:
    """REWRITE the current record. Returns whether another REWRITE is allowed.

    A short read never sets the runtime's read-done flag, and REWRITE clears
    that flag, so a second REWRITE on the same record is status 43.
    """
    if not full_read:
        raise FileError()
    start = pos - rec_size
    data[start:pos] = buf
    return False


def _load(path: Path) -> bytes:
    if not path.is_file():
        raise FileError()
    return path.read_bytes()


def _update_accounts(data: bytearray, buyer: bytes, seller: bytes, ws_amount: bytes) -> None:
    for buf, full, pos in _records(data, ACCOUNT_LEN):
        can_rewrite = full
        if buf[0:4] == buyer:
            buf[24:34] = apply_amount(bytes(buf[24:34]), ws_amount, "sub")
            can_rewrite = _rewrite(data, buf, pos, ACCOUNT_LEN, can_rewrite)
        if buf[0:4] == seller:
            buf[24:34] = apply_amount(bytes(buf[24:34]), ws_amount, "add")
            _rewrite(data, buf, pos, ACCOUNT_LEN, can_rewrite)


def _update_books(data: bytearray, book: bytes, buyer: bytes) -> None:
    for buf, full, pos in _records(data, BOOK_LEN):
        if buf[0:4] == book:
            buf[24:28] = buyer
            _rewrite(data, buf, pos, BOOK_LEN, full)


def _transaction(book: bytes, seller: bytes, buyer: bytes, ws_amount: bytes) -> bytes:
    record = bytearray(TRANS_LEN)
    record[0:4] = book
    record[4:14] = move_display(ws_amount, 2, BALANCE_LEN, 0)
    record[14:18] = seller
    record[18:22] = buyer
    return bytes(record)


def main() -> None:
    base = Path(__file__).resolve().parent
    input_path = base / "src" / "INPUT.DAT"
    accounts_path = base / "data" / "ACCOUNTS.DAT"
    books_path = base / "data" / "BOOKS.DAT"
    transactions_path = base / "data" / "TRANSACTIONS.DAT"

    try:
        raw_input = _load(input_path)
    except FileError:
        sys.exit(1)

    if not raw_input:
        print("Error: Input file is empty")
        return

    inbuf = bytearray(INPUT_LEN)
    take = INPUT_LEN if len(raw_input) >= INPUT_LEN else len(raw_input)
    inbuf[:take] = raw_input[:take]
    buyer = bytes(inbuf[0:4])
    seller = bytes(inbuf[4:8])
    book = bytes(inbuf[8:12])
    ws_amount = move_display(bytes(inbuf[12:22]), 0, WS_AMOUNT_LEN, 2)

    try:
        accounts = _load(accounts_path)
        books = _load(books_path)
    except FileError:
        sys.exit(1)

    buyer_found = False
    seller_found = False
    for buf, _full, _pos in _records(accounts, ACCOUNT_LEN):
        if buf[0:4] == buyer:
            buyer_found = True
        if buf[0:4] == seller:
            seller_found = True

    book_found = False
    valid_owner = False
    for buf, _full, _pos in _records(books, BOOK_LEN):
        if buf[0:4] == book:
            book_found = True
            if buf[24:28] == seller:
                valid_owner = True

    # VALIDATE-USERS-AND-BOOK always displays a single space before returning.
    print(" ")
    if not (buyer_found and seller_found and book_found and valid_owner):
        print("Transaction failed due to validation errors")
        return

    account_data = bytearray(accounts)
    try:
        _update_accounts(account_data, buyer, seller, ws_amount)
    except FileError:
        accounts_path.write_bytes(account_data)
        sys.exit(1)
    accounts_path.write_bytes(account_data)

    book_data = bytearray(books)
    try:
        _update_books(book_data, book, buyer)
    except FileError:
        books_path.write_bytes(book_data)
        sys.exit(1)
    books_path.write_bytes(book_data)

    try:
        existing_tx = _load(transactions_path)
    except FileError:
        sys.exit(1)
    transactions_path.write_bytes(existing_tx + _transaction(book, seller, buyer, ws_amount))
    print("Transaction completed successfully")


if __name__ == "__main__":
    main()
