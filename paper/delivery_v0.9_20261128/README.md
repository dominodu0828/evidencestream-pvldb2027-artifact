EvidenceStream v0.9.2 humanized manuscript package (2026-11-29)

Files include the English manuscript source, compiled PVLDB-style PDF, generated TeX source, bibliography and class/style files, and the two vector figures. The figure_source folder contains the editable PowerPoint and the Python drawing script.

To regenerate main.tex from the Markdown, run: python build_pvldb_2027.py
To compile the PDF from this folder, run these commands in order:
1. pdflatex -interaction=nonstopmode -halt-on-error main.tex
2. bibtex main
3. pdflatex -interaction=nonstopmode -halt-on-error main.tex
4. pdflatex -interaction=nonstopmode -halt-on-error main.tex

The title, abstract, and keywords are unchanged from v0.9. The humanized text is in `01_Manuscript_EN_v0.9.2_humanized_20261129.md` and generated `main.tex`. Experimental claims and profile definitions follow the cited local run records; the manuscript does not include raw run databases.

Public supplementary materials: https://github.com/dominodu0828/evidencestream-pvldb2027-artifact
Reference update (2026-11-29): the manuscript uses corrected NEXMark titles and a consolidated HLS citation. The body received a humanizer edit on 2026-11-29; the title, abstract, keywords, references, and reported numbers are unchanged. The reference audit is in the manuscript workspace at `08_REFERENCE_AUDIT_20261129.md`.
