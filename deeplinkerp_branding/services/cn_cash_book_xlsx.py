"""Read bank workbooks without interpreting Excel formulas or dropping reference digits."""

import re
from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
from pathlib import PurePath
from zipfile import BadZipFile, ZipFile

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from .operating_expense_contract import money

MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_TRANSACTIONS = 1000
HEADERS = {
    "posting_date": ("交易日期", "记账日期", "入账日期", "交易时间", "记账时间", "日期", "date", "transaction date"),
    "reference_number": ("银行流水号", "流水号", "银行参考号", "参考号", "交易流水号", "银行交易流水号",
                         "交易序号", "reference", "bank reference", "transaction id"),
    "counterparty": ("对方户名", "对方名称", "对方单位", "收付款对象", "交易对手", "对方账户名称",
                     "收款人", "付款人", "counterparty", "payee"),
    "summary": ("摘要", "备注", "交易摘要", "银行摘要", "说明", "memo", "description"),
    "purpose": ("用途", "交易用途", "purpose"),
    "income": ("收入", "贷方", "贷方发生额", "贷方金额", "收入金额", "转入金额", "收款金额", "credit", "deposit"),
    "expense": ("支出", "借方", "借方发生额", "借方金额", "支出金额", "转出金额", "付款金额", "debit", "withdrawal"),
    "direction": ("收支方向", "交易方向", "借贷标志", "借贷方向", "收支标志", "方向", "direction"),
    "amount": ("金额", "交易金额", "发生额", "amount", "transaction amount"),
    "currency": ("币种", "交易币种", "货币", "currency"),
}
LABELS = {label: field for field, labels in HEADERS.items() for label in labels}
CURRENCIES = {"人民币": "CNY", "人民币元": "CNY", "人民币rmb": "CNY", "rmb": "CNY", "美元": "USD",
              "港币": "HKD", "欧元": "EUR", "比索": "MXN"}
DIRECTIONS = {
    "income": {"收入", "转入", "收", "贷", "贷方", "c", "credit", "income", "deposit"},
    "expense": {"支出", "转出", "付", "借", "借方", "d", "debit", "expense", "withdrawal"},
}
TOTAL = re.compile(r"^(?:本页|本期|当日)?(?:合计|小计|总计|期初余额|期末余额|total|subtotal)$", re.I)


class WorkbookError(ValueError):
    def __init__(self, label, *values):
        self.label = label
        self.values = values
        super().__init__(label, *values)


def read_workbook(content, filename, currency):
    if PurePath(filename or "").suffix.lower() != ".xlsx" or len(content) > MAX_FILE_BYTES:
        raise WorkbookError("Choose an Excel .xlsx file of up to 8 MB.")
    try:
        with ZipFile(BytesIO(content)) as zipped:
            if sum(member.file_size for member in zipped.infolist()) > 64 * 1024 * 1024:
                raise WorkbookError("The bank workbook is too large. Split it into smaller files.")
        book = load_workbook(BytesIO(content), read_only=True, data_only=False, keep_links=False)
    except (BadZipFile, InvalidFileException, OSError, ValueError, KeyError) as error:
        if isinstance(error, WorkbookError):
            raise
        raise WorkbookError("The Excel workbook could not be read.") from error
    try:
        return _transactions(book, currency)
    finally:
        book.close()


def _transactions(book, currency):
    result = []
    references = set()
    for sheet in book.worksheets:
        if sheet.sheet_state != "visible":
            continue
        columns = {}
        for line, cells in enumerate(sheet.iter_rows(max_col=96), 1):
            values = [cell.value for cell in cells]
            if not columns:
                columns = _column_map(values, sheet.title, line)
                if not columns and line >= 30:
                    break
                continue
            if not any(value is not None and value != "" for value in values):
                continue
            if any(TOTAL.fullmatch(_label(value)) for value in values[:6]) and not _label(values[columns["reference_number"]]):
                continue
            try:
                row = _transaction(cells, columns, currency)
            except ValueError as error:
                raise WorkbookError("Sheet {0}, row {1}: {2}", sheet.title, line, str(error)) from error
            ref = row["reference_number"].casefold()
            if ref in references:
                raise WorkbookError("Repeated bank reference in sheet {0}, row {1}.", sheet.title, line)
            references.add(ref)
            result.append(row)
            if len(result) > MAX_TRANSACTIONS:
                raise WorkbookError("Import up to {0} bank transactions at a time.", MAX_TRANSACTIONS)
    if not result:
        raise WorkbookError("No bank transactions found. Include Date, Bank Reference and either Income and Expense or Direction and Amount.")
    return result


def _label(value):
    return " ".join(str(value if value is not None else "").strip().casefold().split())


def _column_map(values, sheet, line):
    pairs = [(LABELS[_label(value)], index) for index, value in enumerate(values) if _label(value) in LABELS]
    fields = {field: index for field, index in pairs}
    if not {"posting_date", "reference_number"} <= fields.keys() or not (
        {"income", "expense"} & fields.keys() or {"direction", "amount"} <= fields.keys()
    ):
        return {}
    if len(pairs) != len(fields):
        raise WorkbookError("Sheet {0}, row {1} contains duplicate bank columns.", sheet, line)
    return fields


def _transaction(cells, columns, currency):
    def value(field):
        if field in columns:
            cell = cells[columns[field]]
            if cell.data_type in {"f", "e"}:
                raise ValueError("Bank columns must contain values rather than formulas or Excel errors.")
            return cell.value
        return None

    day = _date(value("posting_date"))
    ref = _bank_reference(value("reference_number"), getattr(cells[columns["reference_number"]], "number_format", ""))
    stated = _label(value("currency"))
    if stated and CURRENCIES.get(stated, stated.upper()) != currency:
        raise ValueError("Transaction currency differs from the selected bank account.")
    if {"income", "expense"} & columns.keys():
        amounts = {key: _amount(value(key)) for key in ("income", "expense")}
        directions = [key for key, amount in amounts.items() if amount > 0]
        if len(directions) != 1 or any(amount < 0 for amount in amounts.values()):
            raise ValueError("Enter one positive amount in Income or Expense.")
        direction = directions[0]
        amount = amounts[direction]
    else:
        label = _label(value("direction"))
        direction = next((key for key, options in DIRECTIONS.items() if label in options), None)
        amount = _amount(value("amount"))
        if not direction or not amount or direction == "income" and amount < 0:
            raise ValueError("Enter a valid transaction direction and amount.")
        amount = abs(amount)

    party = str(value("counterparty") or "").strip()
    memo = " · ".join(dict.fromkeys(str(item).strip() for item in (value("summary"), value("purpose")) if item))
    if len(party) > 140 or len(memo) > 1000:
        raise ValueError("Counterparty or bank summary is too long.")
    return {"posting_date": day, "reference_number": ref, "counterparty": party,
            "summary": memo, "direction": direction, "amount": format(amount, ".2f")}


def _date(value):
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value or "").strip()
    parts = re.split(r"[-/.]", text.split(maxsplit=1)[0].split("T", 1)[0]) if text else []
    if re.fullmatch(r"\d{8}", text):
        parts = [text[:4], text[4:6], text[6:]]
    try:
        if len(parts) == 3 and len(parts[0]) == 4 and all(part.isascii() and part.isdecimal() for part in parts):
            return date(*(int(part) for part in parts)).isoformat()
    except ValueError:
        pass
    raise ValueError("Enter a valid transaction date.")


def _bank_reference(value, number_format):
    if type(value) in (float, int) and 0 <= value < 10**15 and value == int(value):
        value = str(int(value))
        if re.fullmatch(r"0+", number_format or ""):
            value = value.zfill(len(number_format))
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 140:
        raise ValueError("Provide a valid bank reference. Store long references as text in Excel.")
    return value.strip()


def _amount(value):
    text = str(value if value is not None else "").strip()
    if text in {"", "-", "--", "—"}:
        return Decimal(0)
    try:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            text = format(Decimal(str(value)), "f")
        text = text.lstrip("￥¥").strip()
        if "," in text and not re.fullmatch(r"-?\d{1,3}(?:,\d{3})+(?:\.\d+)?", text):
            raise ValueError("invalid thousands separator")
        value = money(text.replace(",", ""), precision=2)
        if Decimal(str(float(value))) != value:
            raise ValueError("currency precision loss")
        return value
    except ValueError as error:
        raise ValueError("Enter a valid bank amount with at most two decimal places.") from error
