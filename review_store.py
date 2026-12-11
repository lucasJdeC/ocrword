"""Arquivo de revisão portátil, com imagens incorporadas e gravação atômica."""
import json
import os
import tempfile
from pathlib import Path
from dataclasses import asdict
from zipfile import ZipFile, ZIP_DEFLATED
from .model import Document


def save_review(path, documents, options=None):
    target = Path(path)
    fd, temporary = tempfile.mkstemp(prefix='.revisao_', suffix='.tmp', dir=target.parent)
    os.close(fd)
    try:
        with ZipFile(temporary, 'w', ZIP_DEFLATED) as archive:
            assets = {}
            def pack(filename):
                if not filename:
                    return None
                if not Path(filename).is_file():
                    raise ValueError(f'Imagem da revisão não encontrada: {filename}')
                key = str(Path(filename).resolve())
                if key not in assets:
                    name = f'assets/{len(assets):06d}{Path(filename).suffix.lower()}'
                    archive.write(filename, name)
                    assets[key] = name
                return assets[key]
            records=[]
            for doc in documents:
                raw=asdict(doc)
                for page in raw['pages']:
                    page['image_path']=pack(page['image_path'])
                    for block in page['blocks']:
                        block['image_path']=pack(block['image_path'])
                        block['original_crop_path']=pack(block['original_crop_path'])
                records.append(raw)
            archive.writestr('review.json', json.dumps({'version':1,'documents':records,
                               'options':options or {}},ensure_ascii=False))
        os.replace(temporary,target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def load_review(path, assets_root):
    # Nunca extrai caminhos fornecidos pelo ZIP; cria nomes locais próprios.
    import shutil
    folder=tempfile.mkdtemp(prefix='revisao_',dir=assets_root)
    try:
        with ZipFile(path) as archive:
            if sum(i.file_size for i in archive.infolist()) > 2*1024**3:
                raise ValueError('Revisão maior que o limite de 2 GB descompactados.')
            if archive.getinfo('review.json').file_size > 32*1024**2:
                raise ValueError('Índice de revisão muito grande.')
            raw=json.loads(archive.read('review.json'))
            if raw.get('version') != 1:
                raise ValueError('Versão de revisão não suportada.')
            extracted={}
            def unpack(name):
                if name is None:
                    return None
                if not isinstance(name,str) or not name.startswith('assets/') or '..' in name or '\\' in name:
                    raise ValueError('Caminho de imagem inválido na revisão.')
                if name not in extracted:
                    suffix=Path(name).suffix.lower()
                    if suffix not in ('.png','.jpg','.jpeg','.bmp','.tif','.tiff','.webp'):
                        raise ValueError('Formato de imagem inválido na revisão.')
                    output=Path(folder)/f'{len(extracted):06d}{suffix}'
                    with archive.open(name) as source, output.open('wb') as dest:
                        shutil.copyfileobj(source,dest)
                    extracted[name]=str(output)
                return extracted[name]
            docs=[]
            for record in raw['documents']:
                for page in record['pages']:
                    page['image_path']=unpack(page.get('image_path'))
                    if page['width']<=0 or page['height']<=0:
                        raise ValueError('Dimensão de página inválida.')
                    for block in page['blocks']:
                        block['image_path']=unpack(block.get('image_path'))
                        block['original_crop_path']=unpack(block.get('original_crop_path'))
                doc=Document.from_dict(record)
                if not doc.pages:
                    raise ValueError('Documento sem páginas na revisão.')
                docs.append(doc)
            if not docs:
                raise ValueError('Revisão vazia.')
            options=raw.get('options',{})
            if not isinstance(options,dict):
                raise ValueError('Opções da revisão inválidas.')
            for key in ('document','page'):
                if key in options:
                    options[key]=max(0,int(options[key]))
            return docs,options
    except Exception:
        shutil.rmtree(folder,ignore_errors=True)
        raise
