from __future__ import annotations

from typing import Dict, List
import pdfplumber

from ..models import ReportRow


def extract_existing_report_rows(pdf_path: str, page_numbers: List[int]) -> List[ReportRow]:
    """Extract existing inspection report table rows from report pages using pdfplumber."""
    rows_out: List[ReportRow] = []
    if not page_numbers:
        return rows_out

    with pdfplumber.open(pdf_path) as pdf:
        for pnum in page_numbers:
            if pnum < 1 or pnum > len(pdf.pages):
                continue
            page = pdf.pages[pnum - 1]
            tables = page.extract_tables() or []
            for table in tables:
                if not table or len(table) < 2:
                    continue
                headers = [str(c or "").strip().lower() for c in table[0]]
                col_map: Dict[str, int] = {}
                for idx, h in enumerate(headers):
                    if "balloon" in h or h in ("no", "no.", "id"):
                        col_map["balloon_no"] = idx
                    elif "type" in h:
                        col_map["type"] = idx
                    elif "zone" in h:
                        col_map["zone"] = idx
                    elif "nominal" in h:
                        col_map["nominal"] = idx
                    elif "tolerance" in h or h == "tol":
                        col_map["tolerance"] = idx
                    elif "min" in h:
                        col_map["min_limit"] = idx
                    elif "max" in h:
                        col_map["max_limit"] = idx
                    elif "class" in h:
                        col_map["classification"] = idx
                    # Intentionally ignore any "characteristic" or "description" column

                if "nominal" not in col_map and "balloon_no" not in col_map:
                    continue

                for raw_row in table[1:]:
                    if not raw_row or all(not str(c or "").strip() for c in raw_row):
                        continue

                    def get_val(key: str, default: str = "Not specified") -> str:
                        i = col_map.get(key)
                        if i is None or i >= len(raw_row):
                            return default
                        v = str(raw_row[i] or "").strip()
                        return v if v else default

                    rows_out.append(
                        ReportRow(
                            balloon_no=get_val("balloon_no", ""),
                            type=get_val("type", "Dim"),
                            zone=get_val("zone", "Not specified"),
                            nominal=get_val("nominal", "Not specified"),
                            tolerance=get_val("tolerance", "Not specified"),
                            min_limit=get_val("min_limit", "Not specified"),
                            max_limit=get_val("max_limit", "Not specified"),
                            classification=get_val("classification", "Not specified"),
                        )
                    )

    return rows_out
