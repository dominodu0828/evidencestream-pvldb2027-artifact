# EvidenceStream v0.9.6 figure-fix delivery

This delivery contains the manuscript PDF with the repaired Figure 1 and its editable PowerPoint source.

- `EvidenceStream_PVLDB2027_v0.9.6_figurefix_20261201.pdf`: nine-page manuscript. Figure 1 now uses diagonal dashed replay connectors that clear the HTTP/batch badge and the recovery/backend frames. The bottom benefit text is shortened to fit its pill. Title, abstract, and the remaining manuscript content are unchanged from v0.9.5.
- `01_Manuscript_EN_v0.9.6_figurefix_20261201.md`: manuscript text source.
- `figure_source/EvidenceStream_Academic_Figures_v2_figurefix_20261201.pptx`: editable two-slide PowerPoint source.
- `figure_source/build_evidencestream_figures.py`: generator for the editable PowerPoint.
- `figures/architecture.pdf`: high-resolution figure asset used by the TeX source. It is a raster PDF rendered from the editable PowerPoint at 288 px/in; at manuscript placement its effective resolution is approximately 520 dpi.
- `figures/architecture_figurefix_20261201.png`: high-resolution figure export.
- `replace_figure_in_pdf.py`: reproducible helper to replace Figure 1 in the existing manuscript PDF; expects Figure 1 on page 4 at the fixed PVLDB layout coordinates.
- `export_figure_pdf.py`: exports the PNG figure as a PDF asset.

The original v0.9.3/v0.9.5 packages remain unchanged. This directory is an additive revision.
