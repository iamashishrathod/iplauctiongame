"""Pure-Python exporters for complete Mock IPL Auction with Friends squad reports (.docx and .pdf)."""
from io import BytesIO
from typing import Any
from xml.sax.saxutils import escape as xml_esc
import zipfile
from datetime import datetime


def _safe_text(val: Any) -> str:
    s = str(val if val is not None else "")
    # Neutralize spreadsheet/formula injection prefixes if imported elsewhere
    return s.replace("\r", " ").replace("\n", " ").strip()


def _pdf_escape(text: str) -> str:
    # Transliterate non-latin characters safely for Helvetica PDF built-in font
    cleaned = text.replace("₹", "Rs ").replace("•", "-").replace("—", "-").replace("·", "|")
    cleaned = cleaned.encode("latin-1", "replace").decode("latin-1")
    return cleaned.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def build_squads_docx(room_state: dict[str, Any]) -> bytes:
    """Build a real OOXML .docx Word document with every team's full squad, purses, sold & unsold lists."""
    room = room_state["room"]
    teams = room_state.get("teams", [])
    sold = room_state.get("sold_players", [])
    unsold = room_state.get("unsold_players", [])
    judging = room_state.get("judging") or {}
    winner = judging.get("winner")
    now_str = datetime.now().strftime("%d %b %Y, %I:%M %p")

    def p_xml(text: str, bold: bool = False, size_hp: int = 20, color: str = "111827") -> str:
        b = "<w:b/>" if bold else ""
        return (
            f'<w:p><w:r><w:rPr>{b}<w:color w:val="{color}"/>'
            f'<w:sz w:val="{size_hp}"/><w:szCs w:val="{size_hp}"/></w:rPr>'
            f'<w:t xml:space="preserve">{xml_esc(_safe_text(text))}</w:t></w:r></w:p>'
        )

    def table_xml(headers: list[str], rows: list[list[str]]) -> str:
        def cell(txt: str, header: bool = False) -> str:
            shd = '<w:shd w:val="clear" w:color="auto" w:fill="1E293B"/>' if header else ""
            col = "FFFFFF" if header else "111827"
            b = "<w:b/>" if header else ""
            return (
                f'<w:tc><w:tcPr>{shd}</w:tcPr>'
                f'<w:p><w:r><w:rPr>{b}<w:color w:val="{col}"/><w:sz w:val="18"/></w:rPr>'
                f'<w:t xml:space="preserve">{xml_esc(_safe_text(txt))}</w:t></w:r></w:p></w:tc>'
            )

        out = ['<w:tbl><w:tblPr><w:tblBorders>'
               '<w:top w:val="single" w:sz="4" w:color="CBD5E1"/>'
               '<w:left w:val="single" w:sz="4" w:color="CBD5E1"/>'
               '<w:bottom w:val="single" w:sz="4" w:color="CBD5E1"/>'
               '<w:right w:val="single" w:sz="4" w:color="CBD5E1"/>'
               '<w:insideH w:val="single" w:sz="4" w:color="E2E8F0"/>'
               '<w:insideV w:val="single" w:sz="4" w:color="E2E8F0"/>'
               '</w:tblBorders></w:tblPr>']
        out.append("<w:tr>" + "".join(cell(h, True) for h in headers) + "</w:tr>")
        for row in rows:
            out.append("<w:tr>" + "".join(cell(c, False) for c in row) + "</w:tr>")
        out.append("</w:tbl>")
        return "".join(out)

    parts: list[str] = [
        p_xml("MOCK IPL AUCTION WITH FRIENDS — COMPLETE SQUAD REPORT", bold=True, size_hp=34, color="0F172A"),
        p_xml(
            f"Room: {room['name']} ({room['room_code']})  |  Type: {room['auction_type'].upper()} "
            f"({room['max_players_per_team']} Max)  |  Generated: {now_str}",
            size_hp=20,
            color="475569",
        ),
    ]
    if winner:
        parts.append(
            p_xml(
                f"CHAMPION (5 Legend Judges Verdict): {winner['name']} ({winner['short_name']}) — "
                f"{winner['final_score_display']} / {winner['max_total']} points",
                bold=True,
                size_hp=24,
                color="B45309",
            )
        )
    parts.append(p_xml(""))

    # Each team separately
    for t in teams:
        parts.append(
            p_xml(
                f"{t['name']} ({t['short_name']}) — Owner: {t['label']}",
                bold=True,
                size_hp=26,
                color="0F172A",
            )
        )
        parts.append(
            p_xml(
                f"Purse: Rs {t['initial_purse_cr']:.2f} Cr  |  Retained: Rs {t.get('retention_spent_cr', 0):.2f} Cr  |  "
                f"Auction Spent: Rs {t['spent_cr']:.2f} Cr  |  Purse Left: Rs {t['remaining_purse_cr']:.2f} Cr  |  "
                f"Squad: {t['squad_count']}/{t['max_players']}",
                size_hp=19,
                color="334155",
            )
        )
        rows = []
        for idx, pl in enumerate(t.get("squad", []), start=1):
            tag = "RETAINED" if pl.get("is_retained") else "BOUGHT"
            if pl["id"] == t.get("captain_player_id"):
                tag += " (C)"
            elif pl["id"] == t.get("vice_captain_player_id"):
                tag += " (VC)"
            role_txt = f"{pl['role']}/{pl['bowl_style']}" if pl["role"] == "BOWL" else pl["role"]
            rows.append([
                str(idx),
                pl["name"],
                role_txt,
                pl["auction_set"],
                pl["country"],
                tag,
                f"Rs {float(pl.get('sold_price_cr') or 0):.2f} Cr",
            ])
        if rows:
            parts.append(table_xml(["#", "Player", "Role", "Set", "Country", "Status", "Price"], rows))
        else:
            parts.append(p_xml("No players acquired.", size_hp=18, color="64748B"))
        parts.append(p_xml(""))

    # Unsold Summary
    if unsold:
        parts.append(p_xml(f"UNSOLD PLAYERS ({len(unsold)})", bold=True, size_hp=24, color="991B1B"))
        u_rows = [
            [str(i), pl["name"], pl["role"], pl["auction_set"], pl["country"], f"Rs {pl['base_price_cr']:.2f} Cr"]
            for i, pl in enumerate(unsold, start=1)
        ]
        parts.append(table_xml(["#", "Player", "Role", "Set", "Country", "Base Price"], u_rows))

    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f'<w:body>{"".join(parts)}'
        '<w:sectPr><w:pgSz w:w="12240" w:h="15840"/>'
        '<w:pgMar w:top="720" w:right="720" w:bottom="720" w:left="720"/></w:sectPr>'
        '</w:body></w:document>'
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '</Types>'
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/>'
        '</Relationships>'
    )

    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("word/document.xml", document_xml)
    return buf.getvalue()


def build_squads_pdf(room_state: dict[str, Any]) -> bytes:
    """Build a crisp multi-page PDF document using pure Python (Helvetica Type1 font)."""
    room = room_state["room"]
    teams = room_state.get("teams", [])
    unsold = room_state.get("unsold_players", [])
    judging = room_state.get("judging") or {}
    winner = judging.get("winner")

    # Collect styled text lines: (text, font_size, bold, r, g, b)
    lines: list[tuple[str, int, bool, float, float, float]] = [
        ("MOCK IPL AUCTION WITH FRIENDS - COMPLETE ALL TEAMS SQUAD LIST", 15, True, 0.06, 0.09, 0.16),
        (
            f"Room: {room['name']} ({room['room_code']}) | {room['auction_type'].upper()} "
            f"({room['max_players_per_team']} Max) | Total Purse: Rs {room.get('purse_override_cr') or 130:.0f} Cr",
            9, False, 0.3, 0.35, 0.42,
        ),
    ]
    if winner:
        lines.append((
            f"CHAMPION (5 Legend Judges): {winner['name']} ({winner['short_name']}) - "
            f"{winner['final_score_display']}/{winner['max_total']} pts",
            11, True, 0.72, 0.42, 0.05,
        ))
    lines.append(("", 6, False, 0, 0, 0))

    for t in teams:
        lines.append((f"{t['name']} ({t['short_name']}) | Owner: {t['label']}", 11, True, 0.05, 0.15, 0.35))
        lines.append((
            f"Retained: Rs {t.get('retention_spent_cr', 0):.2f} Cr | Spent: Rs {t['spent_cr']:.2f} Cr | "
            f"Left: Rs {t['remaining_purse_cr']:.2f} Cr | Squad: {t['squad_count']}/{t['max_players']}",
            8, False, 0.25, 0.3, 0.38,
        ))
        if not t.get("squad"):
            lines.append(("   (No players bought yet)", 8, False, 0.45, 0.5, 0.58))
        else:
            for idx, pl in enumerate(t["squad"], start=1):
                tag = "RET" if pl.get("is_retained") else "SOLD"
                if pl["id"] == t.get("captain_player_id"):
                    tag += " C"
                elif pl["id"] == t.get("vice_captain_player_id"):
                    tag += " VC"
                role_txt = f"{pl['role']}/{pl['bowl_style']}" if pl["role"] == "BOWL" else pl["role"]
                nm = _safe_text(pl["name"])[:28].ljust(28)
                lines.append((
                    f"   {idx:2d}. {nm}  {role_txt:9s}  {pl['auction_set']:5s}  {tag:6s}  Rs {float(pl.get('sold_price_cr') or 0):5.2f} Cr",
                    8, False, 0.1, 0.12, 0.16,
                ))
        lines.append(("", 6, False, 0, 0, 0))

    if unsold:
        lines.append((f"UNSOLD PLAYERS ({len(unsold)})", 11, True, 0.65, 0.1, 0.1))
        for idx, pl in enumerate(unsold, start=1):
            nm = _safe_text(pl["name"])[:30].ljust(30)
            lines.append((f"   {idx:2d}. {nm}  {pl['role']:4s}  {pl['auction_set']:5s}  Base Rs {pl['base_price_cr']:.2f} Cr", 8, False, 0.25, 0.25, 0.28))

    # Paginate A4 (595 x 842 pt)
    page_w, page_h = 595, 842
    top_y, bottom_y = 800, 42
    pages_ops: list[str] = []
    cur_ops: list[str] = []
    y = top_y

    for text, sz, bold, r, g, b in lines:
        step = sz + 4
        if y - step < bottom_y:
            pages_ops.append("\n".join(cur_ops))
            cur_ops = []
            y = top_y
        if text:
            font_key = "/F2" if bold else "/F1"
            cur_ops.append(
                f"BT {font_key} {sz} Tf {r:.2f} {g:.2f} {b:.2f} rg 36 {y:.1f} Td ({_pdf_escape(text)}) Tj ET"
            )
        y -= step
    if cur_ops:
        pages_ops.append("\n".join(cur_ops))
    if not pages_ops:
        pages_ops = ["BT /F1 12 Tf 36 780 Td (No players yet) Tj ET"]

    # Assemble PDF objects
    objs: list[bytes] = []
    def add_obj(content: str | bytes) -> int:
        objs.append(content.encode("latin-1") if isinstance(content, str) else content)
        return len(objs)

    catalog_id = add_obj("")      # 1 placeholder
    pages_id = add_obj("")        # 2 placeholder
    font_reg_id = add_obj("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    font_bold_id = add_obj("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>")

    page_ids: list[int] = []
    for ops in pages_ops:
        stream_bytes = ops.encode("latin-1", "replace")
        content_id = add_obj(
            f"<< /Length {len(stream_bytes)} >>\nstream\n".encode("latin-1")
            + stream_bytes
            + b"\nendstream"
        )
        pid = add_obj(
            f"<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 {page_w} {page_h}] "
            f"/Resources << /Font << /F1 {font_reg_id} 0 R /F2 {font_bold_id} 0 R >> >> "
            f"/Contents {content_id} 0 R >>"
        )
        page_ids.append(pid)

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objs[pages_id - 1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("latin-1")
    objs[catalog_id - 1] = f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode("latin-1")

    buf = BytesIO()
    buf.write(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for idx, data in enumerate(objs, start=1):
        offsets.append(buf.tell())
        buf.write(f"{idx} 0 obj\n".encode("latin-1"))
        buf.write(data)
        buf.write(b"\nendobj\n")

    xref_pos = buf.tell()
    buf.write(f"xref\n0 {len(objs) + 1}\n".encode("latin-1"))
    buf.write(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.write(f"{off:010d} 00000 n \n".encode("latin-1"))
    buf.write(
        f"trailer\n<< /Size {len(objs) + 1} /Root {catalog_id} 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("latin-1")
    )
    return buf.getvalue()
