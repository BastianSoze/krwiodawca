import json
from fontTools import subset
from fontTools.ttLib import TTFont
R=str(__import__('pathlib').Path(__file__).resolve().parents[1]/'custom_components/krwiodawca/fonts')+'/'
cps=list(range(0x20,0x7f))+list(range(0xa0,0x180))+[0x2013,0x2014,0x2018,0x2019,0x201c,0x201d,0x201e,0x2022,0x2026,0x2212]
for src,name in (('DejaVuSans','regular'),('DejaVuSans-Bold','bold')):
    o=subset.Options(); o.layout_features=[]; o.hinting=False; o.notdef_outline=True; o.name_IDs=[0,1,2,13,14]; o.glyph_names=False
    f=TTFont(f'/usr/share/fonts/truetype/dejavu/{src}.ttf'); s=subset.Subsetter(o); s.populate(unicodes=cps); s.subset(f); f.save(f'{R}{name}.ttf')
    f=TTFont(f'{R}{name}.ttf'); u=f['head'].unitsPerEm; cm=f.getBestCmap(); h=f['hmtx']
    json.dump({'bbox':[round(getattr(f['head'],k)*1000/u) for k in('xMin','yMin','xMax','yMax')],'ascent':round(f['hhea'].ascent*1000/u),'descent':round(f['hhea'].descent*1000/u),'glyphs':{chr(c):[f.getGlyphID(g),round(h[g][0]*1000/u)] for c,g in cm.items()}},open(f'{R}{name}.json','w'),ensure_ascii=False,separators=(',',':'))
