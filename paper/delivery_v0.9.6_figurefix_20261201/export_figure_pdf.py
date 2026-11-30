from pathlib import Path
from PIL import Image
p=Path(__file__).parent
im=Image.open(p/'figures'/'architecture_figurefix_20261201.png').convert('RGB')
im.save(p/'figures'/'architecture_figurefix_20261201.pdf',format='PDF',resolution=288.0)
print('saved',p/'figures'/'architecture_figurefix_20261201.pdf')
