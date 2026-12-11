"""Histórico do modelo e recortes não destrutivos."""
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
from uuid import uuid4
from PIL import Image


class History:
    def __init__(self, limit=100):
        self.undo=[]
        self.redo=[]
        self.limit=limit
        self.merge_key=None

    def record(self, before, after, label, key=None):
        if asdict(before)==asdict(after):
            return False
        if key is not None and key==self.merge_key and self.undo:
            self.undo[-1]=(self.undo[-1][0],deepcopy(after),label)
        else:
            self.undo.append((deepcopy(before),deepcopy(after),label))
            self.undo=self.undo[-self.limit:]
        self.merge_key=key
        self.redo.clear()
        return True

    def step(self, current, backwards=True):
        source,target=(self.undo,self.redo) if backwards else (self.redo,self.undo)
        if not source:
            return current
        entry=source.pop();target.append(entry);self.merge_key=None
        return deepcopy(entry[0 if backwards else 1])


def crop_block(page, block, bounds, assets):
    if not page.image_path or not Path(page.image_path).is_file():
        raise ValueError('Imagem original da página indisponível.')
    extent=page.image_size or (page.width,page.height)
    x0,y0,x1,y1=bounds
    x0,x1=sorted((max(0,min(extent[0],x0)),max(0,min(extent[0],x1))))
    y0,y1=sorted((max(0,min(extent[1],y0)),max(0,min(extent[1],y1))))
    if x1-x0<2 or y1-y0<2:
        raise ValueError('O recorte deve ter largura e altura de pelo menos 2 pontos.')
    with Image.open(page.image_path) as image:
        sx,sy=image.width/extent[0],image.height/extent[1]
        # Usa a caixa real de pixels como origem também na exportação.
        box=(int(x0*sx),int(y0*sy),min(image.width,int(x1*sx+.999)),min(image.height,int(y1*sy+.999)))
        path=Path(assets)/f'recorte_{uuid4().hex}.png'
        image.crop(box).convert('RGB').save(path)
    if block.original_crop_bbox is None:
        block.original_crop_bbox=list(block.bbox)
        block.original_crop_path=block.image_path
    block.bbox=(box[0]/sx,box[1]/sy,box[2]/sx,box[3]/sy)
    block.image_path=str(path)
    block.reviewed=False


def restore_crop(block):
    if block.original_crop_bbox is not None:
        block.bbox=tuple(block.original_crop_bbox)
        block.image_path=block.original_crop_path
        block.reviewed=False
