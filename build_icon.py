"""Build the Windows icon once with Pillow. No image library needed at runtime."""
from pathlib import Path
from PIL import Image, ImageDraw
from math import cos, sin, pi

dest = Path(__file__).parent / 'skills/chillcompute/scripts'
im = Image.new("RGBA", (512,512))
draw = ImageDraw.Draw(im)
draw.rounded_rectangle((8,8,504,504),128,fill='#102238',outline='#35546c',width=12)
for i in range(6):
    a = i*pi/3
    def point(x,y):
        return (256+cos(a)*x-sin(a)*y,256+sin(a)*x+cos(a)*y)
    color = ['#52f0cc','#5cd9f6','#8cafff','#8cafff','#5cd9f6','#52f0cc'][i]
    for x,y in [(185,0),(104,54),(104,-54)]:
        draw.line([point(64 if y==0 else 156,0),point(x,y)],color,26)
        u,v = point(x,y)
        draw.ellipse((u-13,v-13,u+13,v+13),color)
draw.regular_polygon((256,256,86),6,rotation=30,fill='#e8fdff')
draw.regular_polygon((256,256,48),6,rotation=30,fill='#11253c')
im.save(dest/'chill.ico',sizes=[(i,i) for i in (16,20,24,32,40,48,64,96,128,256)])
im.resize((96,96),Image.Resampling.LANCZOS).save(dest/'chill.png')
