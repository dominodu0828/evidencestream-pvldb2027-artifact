"""
EvidenceStream PVLDB/IEEE Academic Architecture Figures Generator (python-pptx)
==============================================================================
Generates a fully editable, publication-grade PowerPoint (.pptx) containing:
  - Slide 1 (Figure 1): EvidenceStream System Architecture & Cell-State Delta Engine
  - Slide 2 (Figure 2): Coverage Semantics (3-State Disambiguation) & B1 vs. C Update Contrast

Usage:
    pip install python-pptx
    python build_evidencestream_figures.py

Export tip for LaTeX (PVLDB / IEEE):
    1. Open EvidenceStream_Academic_Figures.pptx in PowerPoint.
    2. Select all shapes inside the white figure canvas (excluding the top helper note),
       right-click -> "Save as Picture..." -> SVG/PDF, OR File -> Export -> PDF
       and crop with `pdfcrop`.
    3. Every box, connector, badge, and math label is a native editable vector object.
"""

from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE, MSO_CONNECTOR
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.oxml import parse_xml


# =============================================================================
# 1. Academic Color Palette (PVLDB / SIGMOD / IEEE Clean Editorial Theme)
# =============================================================================
C_NAVY        = RGBColor(0x1B, 0x36, 0x5D)  # Primary structural dark navy
C_SLATE       = RGBColor(0x2B, 0x5B, 0x84)  # Secondary academic steel blue
C_TEAL        = RGBColor(0x17, 0x72, 0x6D)  # Delta / propagation highlight teal
C_AMBER       = RGBColor(0xB8, 0x6B, 0x11)  # Quality gate / policy amber
C_CRIMSON     = RGBColor(0xA6, 0x3A, 0x3A)  # Baseline overhead / conflict accent
C_TEXT_DARK   = RGBColor(0x1E, 0x29, 0x3B)  # Body text slate-900
C_TEXT_MUTED  = RGBColor(0x47, 0x55, 0x69)  # Subtitles / captions slate-600
C_BORDER      = RGBColor(0xCB, 0xD5, 0xE1)  # Crisp light border
C_BORDER_DK   = RGBColor(0x64, 0x74, 0x8B)  # Dashed / secondary connector stroke

BG_ZONE_GRAY   = RGBColor(0xF8, 0xFA, 0xFC) # Neutral panel background
BG_ZONE_BLUE   = RGBColor(0xF0, 0xF5, 0xFA) # Hero engine panel background
BG_CARD_WHITE  = RGBColor(0xFF, 0xFF, 0xFF)
BG_BLUE_TINT   = RGBColor(0xE8, 0xF1, 0xF8)
BG_TEAL_TINT   = RGBColor(0xE6, 0xF4, 0xF1)
BG_AMBER_TINT  = RGBColor(0xFD, 0xF3, 0xE3)
BG_RED_TINT    = RGBColor(0xFC, 0xEC, 0xEC)
BG_SLATE_BADGE = RGBColor(0xE2, 0xE8, 0xF0)

FONT_SANS = "Arial"
FONT_MONO = "Consolas"
CENTER_TEXT = False


# =============================================================================
# 2. Low-Level Drawing Helpers (Native Editable PPTX Vector Primitives)
# =============================================================================
def set_dashed_line(shape, dash_style="dash"):
    """Apply crisp dash style ('dash', 'sysDot', 'lgDash') to a shape outline."""
    ln = shape.line._get_or_add_ln()
    for child in list(ln):
        if child.tag.endswith("prstDash"):
            ln.remove(child)
    prstDash = parse_xml(
        f'<a:prstDash xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" val="{dash_style}"/>'
    )
    ln.append(prstDash)


def set_arrow_heads(connector, tail=True, head=False, width="med", length="med"):
    """Add crisp vector arrowheads to a connector line."""
    ln = connector.line._get_or_add_ln()
    for tag in ("headEnd", "tailEnd"):
        for child in list(ln):
            if child.tag.endswith(tag):
                ln.remove(child)
    if head:
        ln.append(parse_xml(
            f'<a:headEnd xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            f'type="triangle" w="{width}" len="{length}"/>'
        ))
    if tail:
        ln.append(parse_xml(
            f'<a:tailEnd xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            f'type="triangle" w="{width}" len="{length}"/>'
        ))


def set_corner_radius(shape, radius=0.06):
    if shape.adjustments and len(shape.adjustments) > 0:
        shape.adjustments[0] = radius


def add_box(slide, x, y, w, h, fill=BG_CARD_WHITE, line=C_BORDER, line_pt=1.0,
            rounded=True, radius=0.06, dashed=None):
    stype = MSO_SHAPE.ROUNDED_RECTANGLE if rounded else MSO_SHAPE.RECTANGLE
    shp = slide.shapes.add_shape(stype, Inches(x), Inches(y), Inches(w), Inches(h))
    if rounded:
        set_corner_radius(shp, radius)
    if fill is None:
        shp.fill.background()
    else:
        shp.fill.solid()
        shp.fill.fore_color.rgb = fill
    if line is None:
        shp.line.fill.background()
    else:
        shp.line.color.rgb = line
        shp.line.width = Pt(line_pt)
        if dashed:
            set_dashed_line(shp, dashed)
    shp.shadow.inherit = False
    return shp


def add_cylinder(slide, x, y, w, h, fill=BG_BLUE_TINT, line=C_SLATE, line_pt=1.25):
    """Database / Durable Log cylinder symbol."""
    shp = slide.shapes.add_shape(MSO_SHAPE.CAN, Inches(x), Inches(y), Inches(w), Inches(h))
    shp.fill.solid()
    shp.fill.fore_color.rgb = fill
    shp.line.color.rgb = line
    shp.line.width = Pt(line_pt)
    shp.shadow.inherit = False
    return shp


def add_text_runs(slide, x, y, w, h, paragraphs, valign=MSO_ANCHOR.MIDDLE,
                  margin_lr=0.04, margin_tb=0.02):
    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = tb.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = valign
    tf.margin_left = Inches(margin_lr)
    tf.margin_right = Inches(margin_lr)
    tf.margin_top = Inches(margin_tb)
    tf.margin_bottom = Inches(margin_tb)

    for idx, pspec in enumerate(paragraphs):
        p = tf.paragraphs[0] if idx == 0 else tf.add_paragraph()
        p.alignment = PP_ALIGN.CENTER if CENTER_TEXT else pspec.get("align", PP_ALIGN.LEFT)
        if "space_after" in pspec:
            p.space_after = Pt(pspec["space_after"])
        if "space_before" in pspec:
            p.space_before = Pt(pspec["space_before"])
        for run_spec in pspec["runs"]:
            txt = run_spec[0]
            size = run_spec[1]
            bold = run_spec[2] if len(run_spec) > 2 else False
            italic = run_spec[3] if len(run_spec) > 3 else False
            color = run_spec[4] if len(run_spec) > 4 else C_TEXT_DARK
            fname = run_spec[5] if len(run_spec) > 5 else FONT_SANS
            r = p.add_run()
            r.text = txt
            r.font.size = Pt(size)
            r.font.bold = bold
            r.font.italic = italic
            r.font.color.rgb = color
            r.font.name = fname
    return tb


def add_header_bar(slide, x, y, w, h, title, fill=C_NAVY, text_color=BG_CARD_WHITE, font_size=9.4):
    bar = add_box(slide, x, y, w, h, fill=fill, line=None, rounded=True, radius=0.14)
    tf = bar.text_frame
    tf.word_wrap = False
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    tf.margin_left = tf.margin_right = Inches(0.08)
    tf.margin_top = tf.margin_bottom = Inches(0.01)
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    r = p.add_run()
    r.text = title
    r.font.name = FONT_SANS
    r.font.size = Pt(font_size)
    r.font.bold = True
    r.font.color.rgb = text_color
    return bar


def add_arrow(slide, x1, y1, x2, y2, color=C_NAVY, pt=1.5, dashed=None,
              tail_arrow=True, head_arrow=False):
    conn = slide.shapes.add_connector(
        MSO_CONNECTOR.STRAIGHT, Inches(x1), Inches(y1), Inches(x2), Inches(y2)
    )
    conn.line.color.rgb = color
    conn.line.width = Pt(pt)
    if dashed:
        set_dashed_line(conn, dashed)
    set_arrow_heads(conn, tail=tail_arrow, head=head_arrow, width="med", length="med")
    return conn


def add_segment(slide, x1, y1, x2, y2, color=C_BORDER_DK, pt=1.2, dashed=None):
    conn = slide.shapes.add_connector(
        MSO_CONNECTOR.STRAIGHT, Inches(x1), Inches(y1), Inches(x2), Inches(y2)
    )
    conn.line.color.rgb = color
    conn.line.width = Pt(pt)
    if dashed:
        set_dashed_line(conn, dashed)
    return conn


def add_pill_badge(slide, x, y, w, h, text, fill, border, text_color, size=8.0, bold=True):
    shp = add_box(slide, x, y, w, h, fill=fill, line=border, line_pt=0.95, rounded=True, radius=0.45)
    tf = shp.text_frame
    tf.word_wrap = False
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    tf.margin_left = tf.margin_right = Inches(0.04)
    tf.margin_top = tf.margin_bottom = Inches(0.01)
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    r = p.add_run()
    r.text = text
    r.font.name = FONT_SANS
    r.font.size = Pt(size)
    r.font.bold = bold
    r.font.color.rgb = text_color
    return shp


# =============================================================================
# 3. Slide 1 — Figure 1: Full System Architecture & Cell-State Delta Engine
# =============================================================================
def build_slide1_architecture(prs):
    slide = prs.slides.add_slide(prs.slide_layouts[6])

    # Helper note outside export frame
    add_text_runs(slide, 0.32, 0.14, 12.6, 0.34, [{
        "align": PP_ALIGN.LEFT,
        "runs": [
            ("Figure 1 — EvidenceStream Architecture (PVLDB Double-Column Canvas)   ", 11, True, False, C_NAVY),
            ("Delete this note before exporting to PDF/SVG for LaTeX.", 9, False, True, C_TEXT_MUTED)
        ]
    }])

    # Master figure frame (12.73 x 5.95 in, aspect ratio 2.14:1)
    FX, FY, FW, FH = 0.30, 0.58, 12.73, 5.98
    add_box(slide, FX, FY, FW, FH, fill=BG_CARD_WHITE, line=C_BORDER, line_pt=0.75, rounded=False)

    # -------------------------------------------------------------------------
    # ZONE 1: Dual Versioned Input Streams & Fixed Configuration
    # -------------------------------------------------------------------------
    z1x, z1y, z1w, z1h = 0.46, 0.76, 2.16, 4.46
    add_box(slide, z1x, z1y, z1w, z1h, fill=BG_ZONE_GRAY, line=C_BORDER, line_pt=1.0, radius=0.04)
    add_header_bar(slide, z1x + 0.08, z1y + 0.08, z1w - 0.16, 0.32, "1. Versioned Event Streams", fill=C_NAVY, font_size=9.1)

    add_box(slide, z1x + 0.11, z1y + 0.52, z1w - 0.22, 1.26, fill=BG_CARD_WHITE, line=C_SLATE, line_pt=1.15, radius=0.06)
    add_text_runs(slide, z1x + 0.14, z1y + 0.56, z1w - 0.28, 1.18, [
        {"align": PP_ALIGN.LEFT, "space_after": 3, "runs": [("Observation Events ", 8.8, True, False, C_SLATE), ("e_obs", 8.8, True, True, C_SLATE)]},
        {"align": PP_ALIGN.LEFT, "space_after": 3, "runs": [("(eid, a, v, op, k, x)", 7.9, False, False, C_TEXT_DARK, FONT_MONO)]},
        {"align": PP_ALIGN.LEFT, "space_after": 1, "runs": [("• upsert / retract / relocate", 7.8, False, False, C_TEXT_MUTED)]},
        {"align": PP_ALIGN.LEFT, "runs": [("• out-of-order & late versions", 7.8, False, False, C_TEXT_MUTED)]},
    ])

    add_box(slide, z1x + 0.11, z1y + 1.92, z1w - 0.22, 1.26, fill=BG_AMBER_TINT, line=C_AMBER, line_pt=1.15, radius=0.06)
    add_text_runs(slide, z1x + 0.14, z1y + 1.96, z1w - 0.28, 1.18, [
        {"align": PP_ALIGN.LEFT, "space_after": 3, "runs": [("Quality Declarations ", 8.8, True, False, C_AMBER), ("e_decl", 8.8, True, True, C_AMBER)]},
        {"align": PP_ALIGN.LEFT, "space_after": 3, "runs": [("(eid, audit, v, k, d∈{0,1})", 7.7, False, False, C_TEXT_DARK, FONT_MONO)]},
        {"align": PP_ALIGN.LEFT, "space_after": 1, "runs": [("• independent version space", 7.8, False, False, C_TEXT_MUTED)]},
        {"align": PP_ALIGN.LEFT, "runs": [("• e.g., HLS Fmask QA policy", 7.8, False, False, C_TEXT_MUTED)]},
    ])

    add_box(slide, z1x + 0.11, z1y + 3.34, z1w - 0.22, 0.98, fill=BG_CARD_WHITE, line=C_BORDER_DK, line_pt=1.0, radius=0.06, dashed="dash")
    add_text_runs(slide, z1x + 0.14, z1y + 3.38, z1w - 0.28, 0.90, [
        {"align": PP_ALIGN.LEFT, "space_after": 2, "runs": [("Fixed Configuration", 8.7, True, False, C_TEXT_DARK)]},
        {"align": PP_ALIGN.LEFT, "space_after": 2, "runs": [("Universe U, pairs k = (c, b)", 7.8, False, False, C_TEXT_MUTED)]},
        {"align": PP_ALIGN.LEFT, "runs": [("Queries Q, memberships U_q ⊆ U", 7.8, False, False, C_TEXT_MUTED)]},
    ])

    # -------------------------------------------------------------------------
    # ZONE 2: Shared Admission & Durability Layer
    # -------------------------------------------------------------------------
    z2x, z2y, z2w, z2h = 2.88, 0.76, 2.12, 4.46
    add_box(slide, z2x, z2y, z2w, z2h, fill=BG_ZONE_GRAY, line=C_BORDER, line_pt=1.0, radius=0.04)
    add_header_bar(slide, z2x + 0.08, z2y + 0.08, z2w - 0.16, 0.32, "2. Admission & Durability", fill=C_NAVY, font_size=9.1)

    add_box(slide, z2x + 0.11, z2y + 0.54, z2w - 0.22, 1.38, fill=BG_CARD_WHITE, line=C_NAVY, line_pt=1.1, radius=0.06)
    add_text_runs(slide, z2x + 0.14, z2y + 0.58, z2w - 0.28, 1.30, [
        {"align": PP_ALIGN.CENTER, "space_after": 4, "runs": [("Validation & Conflict Guard", 8.7, True, False, C_NAVY)]},
        {"align": PP_ALIGN.LEFT, "space_after": 2, "runs": [("✓ Exact eid+payload → replay", 7.6, False, False, C_TEAL)]},
        {"align": PP_ALIGN.LEFT, "space_after": 2, "runs": [("✗ Payload / ver clash → reject", 7.6, False, False, C_CRIMSON)]},
        {"align": PP_ALIGN.LEFT, "runs": [("• Schema & 64-bit bounds", 7.6, False, False, C_TEXT_MUTED)]},
    ])

    add_arrow(slide, z2x + z2w / 2, z2y + 1.92, z2x + z2w / 2, z2y + 2.26, color=C_NAVY, pt=1.4)

    add_cylinder(slide, z2x + 0.18, z2y + 2.28, z2w - 0.36, 1.36, fill=BG_BLUE_TINT, line=C_SLATE, line_pt=1.3)
    add_text_runs(slide, z2x + 0.22, z2y + 2.54, z2w - 0.44, 1.02, [
        {"align": PP_ALIGN.CENTER, "space_after": 3, "runs": [("Durable Input Log", 9.0, True, False, C_NAVY)]},
        {"align": PP_ALIGN.CENTER, "space_after": 2, "runs": [("SQLite WAL (sync=FULL)", 7.7, False, False, C_TEXT_DARK)]},
        {"align": PP_ALIGN.CENTER, "runs": [("CD/CH shared or ND/NH", 7.4, False, True, C_TEXT_MUTED)]},
    ])

    add_pill_badge(slide, z2x + 0.12, z2y + 3.84, z2w - 0.24, 0.44,
                   "HTTP / Direct • Batch b ∈ {1,16,256}",
                   fill=BG_SLATE_BADGE, border=C_BORDER_DK, text_color=C_TEXT_DARK, size=7.5, bold=True)

    # Arrows Zone 1 -> Zone 2
    add_arrow(slide, z1x + z1w - 0.11, z1y + 1.14, z2x + 0.11, z2y + 1.14, color=C_SLATE, pt=1.5)
    add_arrow(slide, z1x + z1w - 0.11, z1y + 2.54, z2x + 0.11, z2y + 1.54, color=C_AMBER, pt=1.5)

    # -------------------------------------------------------------------------
    # ZONE 3 (HERO): Coverage-Aware Cell-State Delta Engine (C)
    # -------------------------------------------------------------------------
    z3x, z3y, z3w, z3h = 5.30, 0.76, 4.94, 4.46
    add_box(slide, z3x, z3y, z3w, z3h, fill=BG_ZONE_BLUE, line=C_SLATE, line_pt=1.6, radius=0.03)
    add_header_bar(slide, z3x + 0.08, z3y + 0.08, z3w - 0.16, 0.32,
                   "3. Coverage-Aware Cell-State Delta Engine (Proposed Method C)", fill=C_SLATE, font_size=9.2)

    # Stage 3A: Effective Version Resolution
    s3ax, s3ay, s3aw, s3ah = z3x + 0.14, z3y + 0.54, 1.38, 3.08
    add_box(slide, s3ax, s3ay, s3aw, s3ah, fill=BG_CARD_WHITE, line=C_SLATE, line_pt=1.0, radius=0.05)
    add_text_runs(slide, s3ax + 0.04, s3ay + 0.05, s3aw - 0.08, 0.42, [
        {"align": PP_ALIGN.CENTER, "runs": [("Effective Version\nResolution", 8.5, True, False, C_NAVY)]}
    ])
    add_box(slide, s3ax + 0.09, s3ay + 0.56, s3aw - 0.18, 1.06, fill=BG_BLUE_TINT, line=C_SLATE, line_pt=0.9, radius=0.07)
    add_text_runs(slide, s3ax + 0.11, s3ay + 0.60, s3aw - 0.22, 0.98, [
        {"align": PP_ALIGN.CENTER, "space_after": 2, "runs": [("Entity State Map", 8.0, True, False, C_SLATE)]},
        {"align": PP_ALIGN.CENTER, "space_after": 2, "runs": [("a → max v record", 7.5, False, False, C_TEXT_DARK, FONT_MONO)]},
        {"align": PP_ALIGN.CENTER, "runs": [("tombstone / relocate\n(≤ 2 pairs touched)", 7.2, False, True, C_TEXT_MUTED)]},
    ])
    add_box(slide, s3ax + 0.09, s3ay + 1.80, s3aw - 0.18, 1.08, fill=BG_AMBER_TINT, line=C_AMBER, line_pt=0.9, radius=0.07)
    add_text_runs(slide, s3ax + 0.11, s3ay + 1.84, s3aw - 0.22, 1.00, [
        {"align": PP_ALIGN.CENTER, "space_after": 2, "runs": [("Pair QA Map", 8.0, True, False, C_AMBER)]},
        {"align": PP_ALIGN.CENTER, "space_after": 2, "runs": [("k → latest d(k)", 7.5, False, False, C_TEXT_DARK, FONT_MONO)]},
        {"align": PP_ALIGN.CENTER, "runs": [("absent ⇒ d(k) = 0\n(1 pair touched)", 7.2, False, True, C_TEXT_MUTED)]},
    ])

    # Stage 3B: Decoupled Pair State & Quality Gate
    s3bx, s3by, s3bw, s3bh = z3x + 1.72, z3y + 0.54, 1.48, 3.08
    add_box(slide, s3bx, s3by, s3bw, s3bh, fill=BG_CARD_WHITE, line=C_TEAL, line_pt=1.2, radius=0.05)
    add_text_runs(slide, s3bx + 0.04, s3by + 0.05, s3bw - 0.08, 0.42, [
        {"align": PP_ALIGN.CENTER, "runs": [("Decoupled Pair\nState & QA Gate", 8.5, True, False, C_TEAL)]}
    ])
    add_box(slide, s3bx + 0.09, s3by + 0.56, s3bw - 0.18, 0.88, fill=BG_BLUE_TINT, line=C_SLATE, line_pt=1.0, radius=0.08)
    add_text_runs(slide, s3bx + 0.11, s3by + 0.59, s3bw - 0.22, 0.82, [
        {"align": PP_ALIGN.CENTER, "space_after": 2, "runs": [("Ungated State", 8.0, True, False, C_NAVY)]},
        {"align": PP_ALIGN.CENTER, "space_after": 1, "runs": [("n(k), s(k)", 8.4, True, True, C_SLATE)]},
        {"align": PP_ALIGN.CENTER, "runs": [("kept across QA flips", 7.1, False, True, C_TEXT_MUTED)]},
    ])
    add_box(slide, s3bx + 0.09, s3by + 1.58, s3bw - 0.18, 0.62, fill=BG_AMBER_TINT, line=C_AMBER, line_pt=1.1, radius=0.12)
    add_text_runs(slide, s3bx + 0.10, s3by + 1.60, s3bw - 0.20, 0.58, [
        {"align": PP_ALIGN.CENTER, "space_after": 1, "runs": [("Quality Gate", 7.9, True, False, C_AMBER)]},
        {"align": PP_ALIGN.CENTER, "runs": [("v(k)=1{d(k)=1 ∧ n>0}", 7.0, False, False, C_TEXT_DARK, FONT_MONO)]},
    ])
    add_box(slide, s3bx + 0.09, s3by + 2.34, s3bw - 0.18, 0.62, fill=BG_TEAL_TINT, line=C_TEAL, line_pt=1.1, radius=0.08)
    add_text_runs(slide, s3bx + 0.10, s3by + 2.36, s3bw - 0.20, 0.58, [
        {"align": PP_ALIGN.CENTER, "space_after": 1, "runs": [("Cell-State Delta", 8.0, True, False, C_TEAL)]},
        {"align": PP_ALIGN.CENTER, "runs": [("Δg(k)=g_new−g_old", 7.2, True, False, C_TEXT_DARK, FONT_MONO)]},
    ])
    add_arrow(slide, s3bx + s3bw / 2, s3by + 1.44, s3bx + s3bw / 2, s3by + 1.58, color=C_SLATE, pt=1.1)
    add_arrow(slide, s3bx + s3bw / 2, s3by + 2.20, s3bx + s3bw / 2, s3by + 2.34, color=C_TEAL, pt=1.1)

    # Stage 3C: Reverse-Index Delta Push (2-line crisp query cards, zero overflow)
    s3cx, s3cy, s3cw, s3ch = z3x + 3.40, z3y + 0.54, 1.40, 3.08
    add_box(slide, s3cx, s3cy, s3cw, s3ch, fill=BG_CARD_WHITE, line=C_TEAL, line_pt=1.1, radius=0.05)
    add_text_runs(slide, s3cx + 0.04, s3cy + 0.05, s3cw - 0.08, 0.42, [
        {"align": PP_ALIGN.CENTER, "runs": [("Reverse-Index\nDelta Push", 8.5, True, False, C_TEAL)]}
    ])
    add_pill_badge(slide, s3cx + 0.09, s3cy + 0.56, s3cw - 0.18, 0.36,
                   "Rev[k] → {q | k∈U_q}", fill=BG_TEAL_TINT, border=C_TEAL, text_color=C_TEAL, size=7.3)

    q_specs = [
        ("Query q₁ (affected)", "(N₁, S₁, C₁) += Δg", BG_TEAL_TINT, C_TEAL, C_TEAL, True),
        ("Query q₂ (untouched)", "skipped (0 work)",  BG_ZONE_GRAY, C_BORDER, C_TEXT_MUTED, False),
        ("Query q₃ (affected)", "(N₃, S₃, C₃) += Δg", BG_TEAL_TINT, C_TEAL, C_TEAL, True),
    ]
    for i, (qlbl, qtxt, qbg, qbd, qhd, qbold) in enumerate(q_specs):
        qy = s3cy + 1.08 + i * 0.64
        add_box(slide, s3cx + 0.09, qy, s3cw - 0.18, 0.54, fill=qbg, line=qbd, line_pt=1.0, radius=0.09)
        add_text_runs(slide, s3cx + 0.11, qy + 0.03, s3cw - 0.22, 0.48, [
            {"align": PP_ALIGN.CENTER, "space_after": 1, "runs": [(qlbl, 7.3, True, False, qhd)]},
            {"align": PP_ALIGN.CENTER, "runs": [(qtxt, 7.2, qbold, not qbold, C_TEXT_DARK if qbold else C_TEXT_MUTED, FONT_MONO if qbold else FONT_SANS)]},
        ])

    # Bottom callout pill inside Zone 3
    add_pill_badge(slide, z3x + 0.14, z3y + 3.82, z3w - 0.28, 0.48,
                   "Reversible QA flips avoid re-ingestion | O(Σ F(k)) updates, no query rescans",
                   fill=BG_TEAL_TINT, border=C_TEAL, text_color=C_NAVY, size=7.8, bold=True)

    # Connectors into & inside Zone 3
    add_arrow(slide, z2x + z2w - 0.18, z2y + 2.96, s3ax, z2y + 2.96, color=C_NAVY, pt=1.6)
    add_arrow(slide, s3ax + s3aw, s3ay + 1.05, s3bx + 0.09, s3by + 1.00, color=C_SLATE, pt=1.3)
    add_arrow(slide, s3ax + s3aw, s3ay + 2.34, s3bx + 0.09, s3by + 1.89, color=C_AMBER, pt=1.3)
    add_arrow(slide, s3bx + s3bw, s3by + 2.65, s3cx + 0.09, s3cy + 1.35, color=C_TEAL, pt=1.35)
    add_arrow(slide, s3bx + s3bw, s3by + 2.65, s3cx + 0.09, s3cy + 2.63, color=C_TEAL, pt=1.35)

    # -------------------------------------------------------------------------
    # ZONE 4: Complete Five-Field Query Snapshots
    # -------------------------------------------------------------------------
    z4x, z4y, z4w, z4h = 10.52, 0.76, 2.34, 4.46
    add_box(slide, z4x, z4y, z4w, z4h, fill=BG_ZONE_GRAY, line=C_BORDER, line_pt=1.0, radius=0.04)
    add_header_bar(slide, z4x + 0.08, z4y + 0.08, z4w - 0.16, 0.32, "4. Complete Snapshots", fill=C_NAVY, font_size=9.1)

    add_box(slide, z4x + 0.11, z4y + 0.54, z4w - 0.22, 1.70, fill=BG_CARD_WHITE, line=C_NAVY, line_pt=1.15, radius=0.06)
    add_text_runs(slide, z4x + 0.14, z4y + 0.58, z4w - 0.28, 1.62, [
        {"align": PP_ALIGN.CENTER, "space_after": 3, "runs": [("Five-Field Output (∀ q ∈ Q)", 8.5, True, False, C_NAVY)]},
        {"align": PP_ALIGN.CENTER, "space_after": 4, "runs": [("(N_q, S_q, C_q, D_q, R_q)", 8.4, True, False, C_TEAL, FONT_MONO)]},
        {"align": PP_ALIGN.LEFT, "space_after": 1, "runs": [("• N_q, S_q: ", 7.6, True, False, C_TEXT_DARK), ("accepted count & sum", 7.6, False, False, C_TEXT_MUTED)]},
        {"align": PP_ALIGN.LEFT, "space_after": 1, "runs": [("• C_q: ", 7.6, True, False, C_TEXT_DARK), ("covered cell-time pairs", 7.6, False, False, C_TEXT_MUTED)]},
        {"align": PP_ALIGN.LEFT, "runs": [("• D_q=|U_q| fixed; ", 7.6, True, False, C_TEXT_DARK), ("R_q=C_q/D_q", 7.6, False, False, C_TEXT_MUTED)]},
    ])

    add_box(slide, z4x + 0.11, z4y + 2.40, z4w - 0.22, 1.90, fill=BG_CARD_WHITE, line=C_BORDER_DK, line_pt=1.0, radius=0.06)
    add_text_runs(slide, z4x + 0.14, z4y + 2.44, z4w - 0.28, 1.82, [
        {"align": PP_ALIGN.CENTER, "space_after": 4, "runs": [("Three-State Disambiguation", 8.3, True, False, C_NAVY)]},
        {"align": PP_ALIGN.LEFT, "space_after": 3, "runs": [("■ Valid Zero (x=0, d=1)\n", 7.5, True, False, C_TEAL), ("   N=1, S=0, C=1 (R=0.5)", 7.3, False, False, C_TEXT_DARK, FONT_MONO)]},
        {"align": PP_ALIGN.LEFT, "space_after": 3, "runs": [("■ QA-Excluded (x=0, d=0)\n", 7.5, True, False, C_AMBER), ("   N=0, S=0, C=0 (kept!)", 7.3, False, False, C_TEXT_DARK, FONT_MONO)]},
        {"align": PP_ALIGN.LEFT, "runs": [("■ Missing / Retracted\n", 7.5, True, False, C_CRIMSON), ("   N=0, S=0, C=0 (empty)", 7.3, False, False, C_TEXT_DARK, FONT_MONO)]},
    ])

    add_arrow(slide, z3x + z3w, z3y + 1.38, z4x + 0.11, z4y + 1.38, color=C_NAVY, pt=1.6)

    # -------------------------------------------------------------------------
    # BOTTOM STRIP: Orthogonal Fail-Closed Recovery Loop + Pluggable Backends
    # -------------------------------------------------------------------------
    rec_y = 5.42
    add_box(slide, 0.46, rec_y, 4.54, 0.96, fill=BG_ZONE_GRAY, line=C_BORDER_DK, line_pt=1.0, radius=0.08, dashed="dash")
    add_text_runs(slide, 0.54, rec_y + 0.06, 4.38, 0.84, [
        {"align": PP_ALIGN.LEFT, "space_after": 2, "runs": [("Fail-Closed Fault Boundary & Reopen Recovery", 8.5, True, False, C_NAVY)]},
        {"align": PP_ALIGN.LEFT, "runs": [("On derived-state error or process restart: refuse reads/writes → replay durable accepted-input log → reconstruct exact derived state.", 7.6, False, False, C_TEXT_MUTED)]},
    ])
    # Diagonal dashed replay path avoids the HTTP badge and lower backend frame.
    # The first segment leaves the durable log at its lower-left edge and enters
    # the recovery boundary from above; the second connects recovery to Zone 3.
    add_arrow(slide, z2x + 0.18, z2y + 3.64, 2.55, rec_y,
              color=C_BORDER_DK, pt=1.2, dashed="dash", tail_arrow=False, head_arrow=True)
    add_arrow(slide, 5.00, rec_y + 0.48, z3x, z3y + 4.06,
              color=C_BORDER_DK, pt=1.2, dashed="dash", tail_arrow=False, head_arrow=True)

    # Right bottom: Evaluated Alternative Backends Sharing Contract
    add_box(slide, 5.30, rec_y, 7.56, 0.96, fill=BG_ZONE_GRAY, line=C_BORDER_DK, line_pt=1.0, radius=0.06, dashed="dash")
    add_text_runs(slide, 5.42, rec_y + 0.04, 7.32, 0.28, [
        {"align": PP_ALIGN.LEFT, "runs": [("Evaluated Alternative Backends Sharing Identical Event, Durability & Complete-Snapshot Contract:", 8.2, True, False, C_TEXT_DARK)]}
    ])
    backends = [
        ("B0: Full-SQL Reconstruction", "Window-rank full log on every read"),
        ("B1: Indexed Partition Recompute", "SQL cell update + rescan affected U_q"),
        ("B2: Feldera Engine + Adapter", "Compiled SQL view + completion tokens"),
    ]
    for idx, (btitle, bsub) in enumerate(backends):
        bx = 5.42 + idx * 2.47
        add_box(slide, bx, rec_y + 0.36, 2.38, 0.50, fill=BG_CARD_WHITE, line=C_BORDER_DK, line_pt=0.95, radius=0.08)
        add_text_runs(slide, bx + 0.04, rec_y + 0.38, 2.30, 0.46, [
            {"align": PP_ALIGN.CENTER, "space_after": 1, "runs": [(btitle, 7.7, True, False, C_NAVY)]},
            {"align": PP_ALIGN.CENTER, "runs": [(bsub, 7.0, False, False, C_TEXT_MUTED)]},
        ])


# =============================================================================
# 4. Slide 2 — Figure 2: Running Example & B1 vs. C Propagation Contrast
# =============================================================================
def build_slide2_mechanism_contrast(prs):
    global CENTER_TEXT
    CENTER_TEXT = True
    slide = prs.slides.add_slide(prs.slide_layouts[6])

    add_text_runs(slide, 0.32, 0.14, 12.6, 0.34, [{
        "align": PP_ALIGN.LEFT,
        "runs": [
            ("Figure 2 — Coverage Semantics & Update-Path Contrast (Bonus Editable Canvas)   ", 11, True, False, C_NAVY),
            ("Illustrates Section 3.3 Example & why Method C avoids B1 query rescans.", 9, False, True, C_TEXT_MUTED)
        ]
    }])

    FX, FY, FW, FH = 0.30, 0.58, 12.73, 5.78
    add_box(slide, FX, FY, FW, FH, fill=BG_CARD_WHITE, line=C_BORDER, line_pt=0.75, rounded=False)

    # -------------------------------------------------------------------------
    # LEFT PANEL: Running Example for U_q = {a, b}
    # -------------------------------------------------------------------------
    lx, ly, lw, lh = 0.46, 0.76, 5.88, 5.40
    add_box(slide, lx, ly, lw, lh, fill=BG_ZONE_GRAY, line=C_BORDER, line_pt=1.0, radius=0.03)
    add_header_bar(slide, lx + 0.10, ly + 0.10, lw - 0.20, 0.34,
                   "(a) Coverage-Aware State Transitions for Query U_q = {a, b} (D_q = 2)", fill=C_NAVY, font_size=9.1)

    steps = [
        ("t₁: Upsert e₁(a)=0, d(a)=1",  "n(a)=1, s(a)=0", "d(a)=1", "(1, 0, 1, 2, 0.5)", "Valid zero ≠ missing",        BG_TEAL_TINT,  C_TEAL),
        ("t₂: Upsert e₂(a)=7",          "n(a)=2, s(a)=7", "d(a)=1", "(2, 7, 1, 2, 0.5)", "2 entities, 1 pair covered",  BG_BLUE_TINT,  C_SLATE),
        ("t₃: QA Reject d(a)=0",        "n(a)=2, s(a)=7", "d(a)=0", "(0, 0, 0, 2, 0.0)", "Ungated state retained!",     BG_AMBER_TINT, C_AMBER),
        ("t₄: QA Restore d(a)=1",       "n(a)=2, s(a)=7", "d(a)=1", "(2, 7, 1, 2, 0.5)", "Instant restore, no re-read", BG_TEAL_TINT,  C_TEAL),
        ("t₅: Retract e₁, e₂ at a",     "n(a)=0, s(a)=0", "d(a)=1", "(0, 0, 0, 2, 0.0)", "Empty pair drops coverage",   BG_RED_TINT,   C_CRIMSON),
    ]

    add_text_runs(slide, lx + 0.14, ly + 0.52, 1.86, 0.24, [{"align": PP_ALIGN.LEFT,   "runs": [("Event Arrival", 8.0, True, False, C_TEXT_MUTED)]}])
    add_text_runs(slide, lx + 2.08, ly + 0.52, 1.50, 0.24, [{"align": PP_ALIGN.CENTER, "runs": [("Internal State at a", 8.0, True, False, C_TEXT_MUTED)]}])
    add_text_runs(slide, lx + 3.68, ly + 0.52, 2.06, 0.24, [{"align": PP_ALIGN.CENTER, "runs": [("Output (N,S,C,D,R) & Meaning", 8.0, True, False, C_TEXT_MUTED)]}])

    for i, (ev, st1, st2, out, note, bg, col) in enumerate(steps):
        ry = ly + 0.84 + i * 0.87
        add_box(slide, lx + 0.12, ry, 1.84, 0.68, fill=BG_CARD_WHITE, line=col, line_pt=1.05, radius=0.08)
        add_text_runs(slide, lx + 0.16, ry + 0.04, 1.76, 0.60, [
            {"align": PP_ALIGN.LEFT, "runs": [(ev, 8.0, True, False, C_TEXT_DARK)]}
        ])
        add_arrow(slide, lx + 1.96, ry + 0.34, lx + 2.12, ry + 0.34, color=col, pt=1.2)
        add_box(slide, lx + 2.14, ry, 1.44, 0.68, fill=bg, line=col, line_pt=1.0, radius=0.08)
        add_text_runs(slide, lx + 2.16, ry + 0.04, 1.40, 0.60, [
            {"align": PP_ALIGN.CENTER, "space_after": 1, "runs": [(st1, 7.8, True, False, C_TEXT_DARK, FONT_MONO)]},
            {"align": PP_ALIGN.CENTER, "runs": [(st2, 7.6, True, False, col, FONT_MONO)]},
        ])
        add_arrow(slide, lx + 3.58, ry + 0.34, lx + 3.74, ry + 0.34, color=col, pt=1.2)
        add_box(slide, lx + 3.76, ry, 1.98, 0.68, fill=BG_CARD_WHITE, line=C_BORDER_DK, line_pt=0.95, radius=0.08)
        add_text_runs(slide, lx + 3.78, ry + 0.04, 1.94, 0.60, [
            {"align": PP_ALIGN.CENTER, "space_after": 2, "runs": [(out, 8.1, True, False, C_NAVY, FONT_MONO)]},
            {"align": PP_ALIGN.CENTER, "runs": [(note, 7.3, False, True, col)]},
        ])
        if i < len(steps) - 1:
            add_arrow(slide, lx + 1.04, ry + 0.68, lx + 1.04, ry + 0.87, color=C_BORDER_DK, pt=1.0)

    # -------------------------------------------------------------------------
    # RIGHT PANEL: B1 Rescan vs. Method C Delta Propagation
    # -------------------------------------------------------------------------
    rx, ry0, rw, rh = 6.58, 0.76, 6.28, 5.40
    add_box(slide, rx, ry0, rw, rh, fill=BG_ZONE_BLUE, line=C_SLATE, line_pt=1.2, radius=0.03)
    add_header_bar(slide, rx + 0.10, ry0 + 0.10, rw - 0.20, 0.34,
                   "(b) Overlapping-Query Maintenance Cost: B1 Rescan vs. Method C Delta", fill=C_SLATE, font_size=9.1)

    cell_labels = ["k₁", "k₂*", "k₃", "k₄", "k₅", "k₆"]

    # Top half: B1 Rescan
    b1y = ry0 + 0.58
    add_box(slide, rx + 0.14, b1y, rw - 0.28, 2.22, fill=BG_CARD_WHITE, line=C_CRIMSON, line_pt=1.15, radius=0.05)
    add_pill_badge(slide, rx + 0.26, b1y + 0.10, 3.05, 0.30,
                   "B1: Indexed Affected-Partition Recomputation",
                   fill=BG_RED_TINT, border=C_CRIMSON, text_color=C_CRIMSON, size=8.1)
    add_text_runs(slide, rx + 3.40, b1y + 0.10, 2.66, 0.30, [
        {"align": PP_ALIGN.RIGHT, "runs": [("Cost: O(Σ_{q∈Q_T} |U_q|) rescan", 8.2, True, False, C_CRIMSON)]}
    ])

    for idx, cl in enumerate(cell_labels):
        cx = rx + 0.34 + idx * 0.72
        is_changed = (cl == "k₂*")
        add_box(slide, cx, b1y + 0.56, 0.58, 0.44,
                fill=BG_AMBER_TINT if is_changed else BG_ZONE_GRAY,
                line=C_AMBER if is_changed else C_BORDER_DK,
                line_pt=1.4 if is_changed else 0.9, radius=0.12)
        add_text_runs(slide, cx, b1y + 0.58, 0.58, 0.40, [
            {"align": PP_ALIGN.CENTER, "runs": [(cl, 8.6, True, False, C_AMBER if is_changed else C_TEXT_DARK)]}
        ])
    add_text_runs(slide, rx + 4.70, b1y + 0.54, 1.36, 0.50, [
        {"align": PP_ALIGN.LEFT, "runs": [("k₂* updated\n(1 touched pair)", 7.5, True, False, C_AMBER)]}
    ])

    add_box(slide, rx + 0.34, b1y + 1.42, 2.56, 0.64, fill=BG_RED_TINT, line=C_CRIMSON, line_pt=1.0, radius=0.08)
    add_text_runs(slide, rx + 0.38, b1y + 1.44, 2.48, 0.60, [
        {"align": PP_ALIGN.CENTER, "space_after": 1, "runs": [("Affected Query q₁ (U_q1 = {k₁..k₅})", 7.7, True, False, C_CRIMSON)]},
        {"align": PP_ALIGN.CENTER, "runs": [("Rescans all 5 cell states in SQL!", 7.3, False, False, C_TEXT_DARK)]},
    ])
    add_box(slide, rx + 3.16, b1y + 1.42, 2.76, 0.64, fill=BG_RED_TINT, line=C_CRIMSON, line_pt=1.0, radius=0.08)
    add_text_runs(slide, rx + 3.20, b1y + 1.44, 2.68, 0.60, [
        {"align": PP_ALIGN.CENTER, "space_after": 1, "runs": [("Affected Query q₃ (U_q3 = {k₂..k₆})", 7.7, True, False, C_CRIMSON)]},
        {"align": PP_ALIGN.CENTER, "runs": [("Redundantly rescans shared {k₂..k₅}!", 7.3, False, False, C_TEXT_DARK)]},
    ])
    for idx in range(5):
        cx = rx + 0.63 + idx * 0.72
        add_arrow(slide, cx, b1y + 1.00, rx + 1.62, b1y + 1.42, color=C_CRIMSON, pt=0.9, dashed="sysDot")
    for idx in range(1, 6):
        cx = rx + 0.63 + idx * 0.72
        add_arrow(slide, cx, b1y + 1.00, rx + 4.54, b1y + 1.42, color=C_CRIMSON, pt=0.9, dashed="sysDot")

    # Bottom half: Method C Delta Push
    cy = ry0 + 2.98
    add_box(slide, rx + 0.14, cy, rw - 0.28, 2.26, fill=BG_CARD_WHITE, line=C_TEAL, line_pt=1.35, radius=0.05)
    add_pill_badge(slide, rx + 0.26, cy + 0.10, 2.82, 0.30,
                   "Method C: Cell-State Delta Propagation",
                   fill=BG_TEAL_TINT, border=C_TEAL, text_color=C_TEAL, size=8.1)
    add_text_runs(slide, rx + 3.20, cy + 0.10, 2.86, 0.30, [
        {"align": PP_ALIGN.RIGHT, "runs": [("Cost: O(F(k₂*)) push • 0 rescans", 8.2, True, False, C_TEAL)]}
    ])

    for idx, cl in enumerate(cell_labels):
        cx = rx + 0.34 + idx * 0.72
        is_changed = (cl == "k₂*")
        add_box(slide, cx, cy + 0.56, 0.58, 0.44,
                fill=BG_TEAL_TINT if is_changed else BG_ZONE_GRAY,
                line=C_TEAL if is_changed else C_BORDER,
                line_pt=1.5 if is_changed else 0.8, radius=0.12)
        add_text_runs(slide, cx, cy + 0.58, 0.58, 0.40, [
            {"align": PP_ALIGN.CENTER, "runs": [(cl, 8.6, True, False, C_TEAL if is_changed else C_TEXT_MUTED)]}
        ])
    add_pill_badge(slide, rx + 4.68, cy + 0.58, 1.32, 0.40,
                   "Δg(k₂*) ≠ 0", fill=BG_TEAL_TINT, border=C_TEAL, text_color=C_TEAL, size=8.2)

    add_box(slide, rx + 0.34, cy + 1.46, 2.56, 0.64, fill=BG_TEAL_TINT, line=C_TEAL, line_pt=1.15, radius=0.08)
    add_text_runs(slide, rx + 0.38, cy + 1.48, 2.48, 0.60, [
        {"align": PP_ALIGN.CENTER, "space_after": 1, "runs": [("q₁ ∈ Rev[k₂*]", 7.9, True, False, C_TEAL)]},
        {"align": PP_ALIGN.CENTER, "runs": [("(N₁, S₁, C₁) += Δg(k₂*)  [O(1)]", 7.5, True, False, C_TEXT_DARK, FONT_MONO)]},
    ])
    add_box(slide, rx + 3.16, cy + 1.46, 2.76, 0.64, fill=BG_TEAL_TINT, line=C_TEAL, line_pt=1.15, radius=0.08)
    add_text_runs(slide, rx + 3.20, cy + 1.48, 2.68, 0.60, [
        {"align": PP_ALIGN.CENTER, "space_after": 1, "runs": [("q₃ ∈ Rev[k₂*]", 7.9, True, False, C_TEAL)]},
        {"align": PP_ALIGN.CENTER, "runs": [("(N₃, S₃, C₃) += Δg(k₂*)  [O(1)]", 7.5, True, False, C_TEXT_DARK, FONT_MONO)]},
    ])
    k2_cx = rx + 0.63 + 1 * 0.72
    add_arrow(slide, k2_cx, cy + 1.00, rx + 1.62, cy + 1.46, color=C_TEAL, pt=1.8)
    add_arrow(slide, k2_cx, cy + 1.00, rx + 4.54, cy + 1.46, color=C_TEAL, pt=1.8)


def main():
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)

    build_slide1_architecture(prs)
    build_slide2_mechanism_contrast(prs)

    out_path = "EvidenceStream_Academic_Figures_v2_figurefix_20261201.pptx"
    prs.save(out_path)
    print(f"Successfully generated editable PPTX: {out_path}")


if __name__ == "__main__":
    main()

