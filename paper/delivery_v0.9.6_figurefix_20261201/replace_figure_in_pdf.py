from PIL import Image
from pathlib import Path
import fitz
base=Path(r'D:\PVLDB_2027\EvidenceStream\paper_draft_v1_20261119')
out=base/'delivery_v0.9.6_figurefix_20261201'
slide=Image.open(out/'rendered_3x'/'slide-1.png').convert('RGB')
# Crop the editable PPT slide's main figure frame (slide coordinates: x=.30, y=.58, w=12.73, h=5.98 in).
scale=288
box=tuple(round(v*scale) for v in (0.30,0.58,0.30+12.73,0.58+5.98))
figure=slide.crop(box)
figure_path=out/'figures'/'architecture_figurefix_20261201.png'
figure.save(figure_path, optimize=True)
source=base/'01_Manuscript_EN_v0.9.5_author_emails_20261201.pdf'
target=out/'EvidenceStream_PVLDB2027_v0.9.6_figurefix_20261201.pdf'
doc=fitz.open(source)
page=doc[3]
rect=fitz.Rect(54,85,558,323)
page.add_redact_annot(rect,fill=(1,1,1))
page.apply_redactions(images=0,graphics=1,text=1)
page.insert_image(rect,filename=str(figure_path),keep_proportion=False)
doc.save(target,garbage=4,deflate=True)
print('figure_px',figure.size,'figure_path',figure_path,'pdf',target,'pdf_bytes',target.stat().st_size)
