import io
from datetime import datetime
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

def build_excel_quote(project, items) -> io.BytesIO:
    """
    Genera un archivo Excel (.xlsx) formal con fórmulas automáticas de cálculo
    para un proyecto de cotización de SpiderWeb (Voyant / Cirion Tech).
    """
    wb = Workbook()
    ws = wb.active
    ws.title = f"COT-{project.project_id:04d}"
    ws.views.sheetView[0].showGridLines = True

    # Paleta monocromática corporativa
    header_fill = PatternFill(start_color="18181B", end_color="18181B", fill_type="solid") # Zinc 900
    sub_fill = PatternFill(start_color="F4F4F5", end_color="F4F4F5", fill_type="solid") # Zinc 100
    total_fill = PatternFill(start_color="27272A", end_color="27272A", fill_type="solid") # Zinc 800

    font_title = Font(name="Segoe UI", size=15, bold=True, color="FAFAFA")
    font_sub = Font(name="Segoe UI", size=9, bold=False, color="A1A1AA")
    font_bold = Font(name="Segoe UI", size=10, bold=True)
    font_normal = Font(name="Segoe UI", size=10, bold=False)
    font_white_bold = Font(name="Segoe UI", size=10, bold=True, color="FAFAFA")
    font_code = Font(name="Consolas", size=9, bold=False)

    border_thin = Border(
        left=Side(style='thin', color='E4E4E7'),
        right=Side(style='thin', color='E4E4E7'),
        top=Side(style='thin', color='E4E4E7'),
        bottom=Side(style='thin', color='E4E4E7')
    )
    border_double_bottom = Border(
        top=Side(style='thin', color='27272A'),
        bottom=Side(style='double', color='27272A')
    )

    # 1. ENCABEZADO CORPORATIVO
    ws.merge_cells("A1:I2")
    title_cell = ws["A1"]
    title_cell.value = "SPIDERWEB — EXPEDIENTE DE COTIZACIÓN IT"
    title_cell.font = font_title
    title_cell.fill = header_fill
    title_cell.alignment = Alignment(horizontal="center", vertical="center")

    # Metadatos del Proyecto
    ws["A4"] = "PROYECTO:"
    ws["B4"] = project.project_name
    ws["A5"] = "CLIENTE / SEDE:"
    ws["B5"] = project.client_name
    ws["A6"] = "ESTADO:"
    ws["B6"] = project.status

    ws["G4"] = "FOLIO:"
    ws["H4"] = f"COT-{project.project_id:04d}"
    ws["G5"] = "EMISIÓN:"
    ws["H5"] = datetime.now().strftime("%d/%m/%Y %H:%M")
    ws["G6"] = "MONEDA:"
    ws["H6"] = "USD ($)"

    for r in range(4, 7):
        ws[f"A{r}"].font = font_bold
        ws[f"B{r}"].font = font_normal
        ws[f"G{r}"].font = font_bold
        ws[f"H{r}"].font = font_code

    # 2. ENCABEZADOS DE LA TABLA
    headers = [
        ("Ítem", 6),
        ("Hardware / Descripción del Equipo", 38),
        ("Proveedor Fuente", 18),
        ("Cant.", 8),
        ("Costo Unit. ($)", 15),
        ("Flete Unit. ($)", 14),
        ("Margen %", 11),
        ("P. Unit. Venta ($)", 16),
        ("Subtotal Venta ($)", 18),
    ]

    header_row = 8
    for col_idx, (h_name, width) in enumerate(headers, start=1):
        cell = ws.cell(row=header_row, column=col_idx, value=h_name)
        cell.font = font_white_bold
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center", vertical="center")
        col_letter = get_column_letter(col_idx)
        ws.column_dimensions[col_letter].width = width

    # 3. FILAS DE PRODUCTOS CON FÓRMULAS
    start_row = 9
    current_row = start_row

    for idx, item in enumerate(items, start=1):
        ws.cell(row=current_row, column=1, value=idx).alignment = Alignment(horizontal="center")
        
        # Descripción
        desc_text = item.product_name
        if item.offer_title and item.offer_title != item.product_name:
            desc_text += f"\n({item.offer_title})"
        desc_cell = ws.cell(row=current_row, column=2, value=desc_text)
        desc_cell.alignment = Alignment(wrap_text=True, vertical="center")

        # Proveedor
        ws.cell(row=current_row, column=3, value=item.vendor_name or "Desconocido").alignment = Alignment(horizontal="center")

        # Cantidad
        qty_cell = ws.cell(row=current_row, column=4, value=item.quantity)
        qty_cell.alignment = Alignment(horizontal="center")
        qty_cell.number_format = '#,##0'

        # Costo Unitario
        cost_cell = ws.cell(row=current_row, column=5, value=float(item.unit_cost_usd or 0))
        cost_cell.number_format = '$#,##0.00'

        # Flete Unitario
        flete_cell = ws.cell(row=current_row, column=6, value=float(item.shipping_usd or 0))
        flete_cell.number_format = '$#,##0.00'

        # Margen %
        margin_pct = float(item.margin_percentage or 0) / 100.0
        margin_cell = ws.cell(row=current_row, column=7, value=margin_pct)
        margin_cell.number_format = '0.0%'

        # Fórmula Precio Unitario: =(E{row}+F{row})*(1+G{row})
        unit_price_formula = f"=(E{current_row}+F{current_row})*(1+G{current_row})"
        price_cell = ws.cell(row=current_row, column=8, value=unit_price_formula)
        price_cell.number_format = '$#,##0.00'
        price_cell.font = font_bold

        # Fórmula Subtotal: =D{row}*H{row}
        subtotal_formula = f"=D{current_row}*H{current_row}"
        sub_cell = ws.cell(row=current_row, column=9, value=subtotal_formula)
        sub_cell.number_format = '$#,##0.00'
        sub_cell.font = font_bold

        # Bordes y fuentes
        for c in range(1, 10):
            ws.cell(row=current_row, column=c).border = border_thin
            if c not in (8, 9):
                ws.cell(row=current_row, column=c).font = font_normal

        current_row += 1

    if len(items) == 0:
        ws.merge_cells(start_row=current_row, start_column=1, end_row=current_row, end_column=9)
        empty_cell = ws.cell(row=current_row, column=1, value="No hay ítems en esta cotización.")
        empty_cell.alignment = Alignment(horizontal="center")
        current_row += 1

    # 4. TOTALES CON FÓRMULAS
    totals_start = current_row + 1

    # Subtotal Neto
    ws.cell(row=totals_start, column=8, value="SUBTOTAL VENTA:").font = font_bold
    subtotal_cell = ws.cell(row=totals_start, column=9, value=f"=SUM(I{start_row}:I{current_row-1})")
    subtotal_cell.font = font_bold
    subtotal_cell.number_format = '$#,##0.00'

    # Impuesto IGV 18%
    ws.cell(row=totals_start+1, column=8, value="IGV (18%):").font = font_bold
    igv_cell = ws.cell(row=totals_start+1, column=9, value=f"=I{totals_start}*0.18")
    igv_cell.font = font_bold
    igv_cell.number_format = '$#,##0.00'

    # Gran Total
    ws.cell(row=totals_start+2, column=8, value="TOTAL GENERAL:").font = font_white_bold
    ws.cell(row=totals_start+2, column=8).fill = total_fill
    total_cell = ws.cell(row=totals_start+2, column=9, value=f"=I{totals_start}+I{totals_start+1}")
    total_cell.font = font_white_bold
    total_cell.fill = total_fill
    total_cell.number_format = '$#,##0.00'
    total_cell.border = border_double_bottom

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    return output
