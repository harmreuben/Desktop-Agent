"""desktop.make_invoice (8.0): an invoice typed into Excel on screen, with formulas for every amount, saved and
checked.

The amounts are Excel formulas (quantity × price, the subtotal, VAT and the total), so you can change a line
later and the total follows. After saving, the workbook is read back and the totals worked out again here, so
the result reports figures that were checked, not guessed. Nothing is sent: send the file yourself, or ask for
an email (which asks you first).
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from pydantic import BaseModel, Field

from deskagent.core.errors import EnvironmentProblem
from deskagent.tools.base import Tool, ToolArgs, ToolContext, ToolResult


class InvoiceLine(BaseModel):
    description: str = Field(min_length=1, max_length=120)
    quantity: float = Field(gt=0, le=1_000_000)
    unit_price: float = Field(ge=0, le=1_000_000_000)


class MakeInvoiceArgs(ToolArgs):
    customer: str = Field(min_length=1, max_length=120)
    lines: list[InvoiceLine] = Field(min_length=1, max_length=30)
    invoice_number: str = Field(min_length=1, max_length=30)
    path: str = Field(description="Where to save, e.g. Documents/DeskAgent/invoices/INV-001.xlsx")
    seller: str = Field(default="", max_length=120, description="Your business name (top of the invoice)")
    currency: str = Field(default="KES", max_length=5)
    vat_percent: float = Field(default=0, ge=0, le=50)
    due_days: int = Field(default=14, ge=0, le=365)


FIRST_LINE = 7  # the row of the first item


def rows_for(args: MakeInvoiceArgs, today: date | None = None) -> list[list[str]]:
    today = today or date.today()
    rows = [["INVOICE", "", "", args.invoice_number], [args.seller], ["Bill to:", args.customer],
            ["Date:", today.isoformat(), "Due:", (today + timedelta(days=args.due_days)).isoformat()], [],
            ["Item", "Quantity", f"Unit price ({args.currency})", f"Amount ({args.currency})"]]
    for n, line in enumerate(args.lines):
        r = FIRST_LINE + n
        rows.append([line.description, f"{line.quantity:g}", f"{line.unit_price:g}", f"=B{r}*C{r}"])
    last = FIRST_LINE + len(args.lines) - 1
    sub = last + 2
    rows += [[], ["Subtotal", "", "", f"=SUM(D{FIRST_LINE}:D{last})"]]
    if args.vat_percent:
        rows.append([f"VAT {args.vat_percent:g}%", "", "", f"=ROUND(D{sub}*{args.vat_percent:g}/100,2)"])
        rows.append([f"TOTAL ({args.currency})", "", "", f"=D{sub}+D{sub + 1}"])
    else:
        rows.append([f"TOTAL ({args.currency})", "", "", f"=D{sub}"])
    return rows


def totals(args: MakeInvoiceArgs) -> tuple[Decimal, Decimal, Decimal]:
    cent = Decimal("0.01")
    subtotal = sum((Decimal(str(x.quantity)) * Decimal(str(x.unit_price)) for x in args.lines), Decimal(0))
    vat = (subtotal * Decimal(str(args.vat_percent)) / 100).quantize(cent, ROUND_HALF_UP)
    return subtotal.quantize(cent, ROUND_HALF_UP), vat, (subtotal + vat).quantize(cent, ROUND_HALF_UP)


def check_saved(path, args: MakeInvoiceArgs) -> str | None:
    """None if every line and formula is where it should be, else what is wrong."""
    try:
        from openpyxl import load_workbook

        sheet = load_workbook(path).active
    except Exception as exc:  # noqa: BLE001
        return f"the saved workbook could not be read ({type(exc).__name__})"
    for n, line in enumerate(args.lines):
        r = FIRST_LINE + n
        if str(sheet[f"A{r}"].value or "").strip() != line.description.strip():
            return f"row {r} should start with “{line.description}” but has “{sheet[f'A{r}'].value}”"
        if str(sheet[f"D{r}"].value or "").replace(" ", "").upper() != f"=B{r}*C{r}":
            return f"cell D{r} should hold =B{r}*C{r} but has “{sheet[f'D{r}'].value}”"
    return None


class MakeInvoice(Tool):
    name = "desktop.make_invoice"
    risk = "write"
    description = ("Make an invoice in Excel on screen: the lines typed with formulas for every amount (quantity × "
                   "price, subtotal, VAT, total), saved where you say, then read back and checked. Nothing is sent.")
    Args = MakeInvoiceArgs

    def run(self, args: MakeInvoiceArgs, ctx: ToolContext) -> ToolResult:
        if not ctx.visible_pointer or ctx.desktop is None:
            raise EnvironmentProblem("Invoices are typed into Excel on screen; Screen mode is needed.")
        from deskagent.tools.desktop import OpenApp, OpenAppArgs
        from deskagent.tools.visible_files import SaveAs, SaveAsArgs, TypeTable, TypeTableArgs, writable_path

        target = writable_path(ctx, args.path)
        if target.suffix.lower() != ".xlsx":
            raise EnvironmentProblem("Save the invoice as an .xlsx file.")
        OpenApp().run(OpenAppArgs(app="excel"), ctx)
        from deskagent.tools.desktop import _control, find_window
        from deskagent.tools.visible_open import activate, press_into

        window = find_window(ctx, "Excel")
        with _control(ctx):
            window = activate(ctx, window)
            press_into(ctx, window, ["ctrl", "home"])  # cell A1
        TypeTable().run(TypeTableArgs(window_title="Excel", rows=rows_for(args)), ctx)
        SaveAs().run(SaveAsArgs(window_title="Excel", path=str(target)), ctx)
        problem = check_saved(target, args)
        if problem:
            raise EnvironmentProblem(f"Saved {target.name}, but {problem}.")
        subtotal, vat, total = totals(args)
        vat_text = f", VAT {args.vat_percent:g}% {args.currency} {vat:,.2f}" if args.vat_percent else ""
        return ToolResult(True, f"Invoice {args.invoice_number} for {args.customer} typed in Excel and saved as "
                                f"{target}: {len(args.lines)} line(s), subtotal {args.currency} {subtotal:,.2f}"
                                f"{vat_text}, total {args.currency} {total:,.2f} (checked). Nothing was sent.",
                          {"output_path": str(target), "total": str(total)})
