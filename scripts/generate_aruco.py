"""
Generate 4 printable ArUco markers (DICT_4X4_50, IDs 0..3) with white borders
and a combined A4-ready print sheet.

Layout on cardboard lot (outside the 4 parking slots):
    ID 0: Top-Left      ID 1: Top-Right
    ID 3: Bottom-Left   ID 2: Bottom-Right
"""

from pathlib import Path
import cv2
import numpy as np


OUT_DIR = Path(__file__).resolve().parent.parent / "aruco_markers"
OUT_DIR.mkdir(parents=True, exist_ok=True)

MARKERS = [
    (0, "top_left", "ID 0 - TOP LEFT (Tren-Trai)"),
    (1, "top_right", "ID 1 - TOP RIGHT (Tren-Phai)"),
    (2, "bottom_right", "ID 2 - BOTTOM RIGHT (Duoi-Phai)"),
    (3, "bottom_left", "ID 3 - BOTTOM LEFT (Duoi-Trai)"),
]


def make_marker_card(dictionary, marker_id: int, label: str, marker_px: int = 500, border_px: int = 100) -> np.ndarray:
    """Create a single marker image with a crisp white quiet zone and label below."""
    marker = cv2.aruco.generateImageMarker(dictionary, marker_id, marker_px)
    # Add generous white quiet zone around the marker
    padded = cv2.copyMakeBorder(
        marker,
        border_px,
        border_px + 70,  # extra space at bottom for human-readable label
        border_px,
        border_px,
        cv2.BORDER_CONSTANT,
        value=255,
    )
    card = cv2.cvtColor(padded, cv2.COLOR_GRAY2BGR)

    # Light gray dashed/thin cut guide around the outer edge
    h, w = card.shape[:2]
    cv2.rectangle(card, (2, 2), (w - 3, h - 3), (180, 180, 180), 2)

    # Draw label outside the white quiet zone
    font = cv2.FONT_HERSHEY_SIMPLEX
    scale = 0.85
    thickness = 2
    (tw, th), _ = cv2.getTextSize(label, font, scale, thickness)
    tx = (w - tw) // 2
    ty = h - 25
    cv2.putText(card, label, (tx, ty), font, scale, (40, 40, 40), thickness, cv2.LINE_AA)
    return card


def main():
    dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)

    cards = {}
    for marker_id, slug, label in MARKERS:
        card = make_marker_card(dictionary, marker_id, label)
        out_path = OUT_DIR / f"aruco_id{marker_id}_{slug}.png"
        cv2.imwrite(str(out_path), card)
        cards[marker_id] = card
        print(f"Saved: {out_path}")

    # Build a single A4 portrait sheet (2480 x 3508 at 300 DPI -> scaled cleanly to 1654 x 2339 at 200 DPI)
    sheet_w, sheet_h = 1654, 2339
    sheet = np.full((sheet_h, sheet_w, 3), 255, dtype=np.uint8)

    title = "Smart Parking Vision - ArUco Markers (DICT_4X4_50)"
    subtitle = "Cut along gray boxes. Keep white borders intact! Place outside the 4 slots."
    cv2.putText(sheet, title, (120, 120), cv2.FONT_HERSHEY_SIMPLEX, 1.35, (0, 0, 0), 3, cv2.LINE_AA)
    cv2.putText(sheet, subtitle, (120, 180), cv2.FONT_HERSHEY_SIMPLEX, 0.85, (80, 80, 80), 2, cv2.LINE_AA)

    # Place 2x2 grid matching physical layout:
    # Top row: ID 0 (Left), ID 1 (Right)
    # Bottom row: ID 3 (Left), ID 2 (Right)
    grid = [
        (0, 100, 260),
        (1, 860, 260),
        (3, 100, 1180),
        (2, 860, 1180),
    ]
    for marker_id, x, y in grid:
        card = cards[marker_id]
        ch, cw = card.shape[:2]
        sheet[y : y + ch, x : x + cw] = card

    sheet_path = OUT_DIR / "aruco_print_sheet_A4.png"
    cv2.imwrite(str(sheet_path), sheet)
    print(f"Saved A4 print sheet: {sheet_path}")


if __name__ == "__main__":
    main()
