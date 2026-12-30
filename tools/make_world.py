# Our own small world for loading: a round deck on a lake at dusk, low hills, pines, lanterns, stars.  Rendered as a panorama from the deck's middle at 1.6 m.
# blender -b --factory-startup -P make_world.py -- OUT.png WIDTH SAMPLES
import bpy,math,random,sys
from mathutils import noise,Vector
out,W,N=sys.argv[sys.argv.index('--')+1:];W=int(W);N=int(N);random.seed(7)
for o in list(bpy.data.objects):bpy.data.objects.remove(o)
s=bpy.context.scene;D=bpy.data
def mat(name,col,rough=.9,emit=0,ecol=None):
    m=D.materials.new(name);m.use_nodes=True;b=next(n for n in m.node_tree.nodes if n.type=='BSDF_PRINCIPLED')
    b.inputs['Base Color'].default_value=(*col,1);b.inputs['Roughness'].default_value=rough
    if emit:b.inputs['Emission Color'].default_value=(*(ecol or col),1);b.inputs['Emission Strength'].default_value=emit
    return m
def mesh(name,v,f,ms,idx=None,smooth=False):
    me=D.meshes.new(name);me.from_pydata(v,[],f);o=D.objects.new(name,me);s.collection.objects.link(o)
    for m in (ms if isinstance(ms,list) else [ms]):me.materials.append(m)
    if idx:
        for p,i in zip(me.polygons,idx):p.material_index=i
    for p in me.polygons:p.use_smooth=smooth
    return o
def cone(v,f,x,y,z,r,h,k,turn=0,top=0):
    i=len(v);v+=[(x+r*math.cos(turn+a*2*math.pi/k),y+r*math.sin(turn+a*2*math.pi/k),z) for a in range(k)]
    if top:
        v+=[(x+top*math.cos(turn+a*2*math.pi/k),y+top*math.sin(turn+a*2*math.pi/k),z+h) for a in range(k)]
        f+=[(i+a,i+(a+1)%k,i+k+(a+1)%k,i+k+a) for a in range(k)]+[tuple(range(i+k,i+2*k))]
    else:v.append((x,y,z+h));f+=[(i+a,i+(a+1)%k,i+k) for a in range(k)]
# land: a ring of hills around the lake
def height(x,y):
    r=math.hypot(x,y);a=math.atan2(y,x);shore=26+7*noise.noise(Vector((math.cos(a)*1.6,math.sin(a)*1.6,3)))
    if r<shore-3:return -2
    t=min(max((r-shore)/60,0),1);n=noise.fractal(Vector((x*.02,y*.02,1)),1,2,4)
    far=min(max((r-85)/110,0),1);peak=abs(noise.fractal(Vector((math.cos(a)*2.4,math.sin(a)*2.4,r*.006)),1,2.1,4))
    return -.8+(r-shore+3)*.09+t*7*(.6+n)+far*far*(18+95*peak)
rings=[22*1.052**i for i in range(48)];K=220;v=[];f=[];ix=[]
for i,r in enumerate(rings):
    for k in range(K):
        a=2*math.pi*(k+.5*(i%2))/K;q=r*(1+.012*random.uniform(-1,1));v.append((q*math.cos(a),q*math.sin(a),height(q*math.cos(a),q*math.sin(a))))
for i in range(len(rings)-1):
    for k in range(K):
        a,b,c,d=i*K+k,i*K+(k+1)%K,(i+1)*K+(k+1)%K,(i+1)*K+k
        for t in ((a,b,d),(b,c,d)) if i%2==0 else ((a,b,c),(a,c,d)):
            f.append(t[::-1]);z=sum(v[q][2] for q in t)/3;r=math.hypot(*v[t[0]][:2]);ix.append(0 if z<1.1 else 1 if z<15 else 2 if z<44 else 3)
mesh('land',v,f,[mat('sand',(.36,.27,.2)),mat('grass',(.055,.13,.085)),mat('rock',(.13,.13,.2)),mat('snow',(.55,.58,.75))],ix)
# lake
m=mat('water',(.01,.03,.06),.06);b=next(n for n in m.node_tree.nodes if n.type=='BSDF_PRINCIPLED');b.inputs['Metallic'].default_value=.55
nt=m.node_tree;tx=nt.nodes.new('ShaderNodeTexNoise');tx.inputs['Scale'].default_value=1.1;bp=nt.nodes.new('ShaderNodeBump');bp.inputs['Strength'].default_value=.05
gc=nt.nodes.new('ShaderNodeNewGeometry');nt.links.new(gc.outputs['Position'],tx.inputs['Vector']);nt.links.new(tx.outputs[0],bp.inputs['Height']);nt.links.new(bp.outputs[0],b.inputs['Normal'])
mesh('lake',[(-60,-60,-.55),(60,-60,-.55),(60,60,-.55),(-60,60,-.55)],[(0,1,2,3)],m)
# deck: planks cut to a circle, and a stone rim
wood=[mat('w%d'%i,c,.65) for i,c in enumerate(((.20,.115,.07),(.24,.14,.085),(.17,.10,.062)))];v=[];f=[];ix=[];R=3.4;w=.24;n=int(R/w)
for i in range(-n,n+1):
    y=i*w;L=math.sqrt(max(R*R-(abs(y)+w/2)**2,0));cut=random.uniform(-.6,.6)*L
    for x0,x1 in ((-L,cut-.01),(cut+.01,L)):
        if x1-x0<.05:continue
        z=random.uniform(-.004,.004);q=len(v);y0,y1=y-w/2+.007,y+w/2-.007
        v+=[(x0,y0,z),(x1,y0,z),(x1,y1,z),(x0,y1,z),(x0,y0,-.06),(x1,y0,-.06),(x1,y1,-.06),(x0,y1,-.06)]
        f+=[(q,q+1,q+2,q+3),(q,q+4,q+5,q+1),(q+1,q+5,q+6,q+2),(q+2,q+6,q+7,q+3),(q+3,q+7,q+4,q)];ix+=[random.randrange(3)]*5
mesh('deck',v,f,wood,ix)
v=[];f=[];K=72
for r,z in ((R-.02,-.5),(R-.02,.05),(R+.3,.05),(R+.3,-1.2)):v+=[(r*math.cos(2*math.pi*k/K),r*math.sin(2*math.pi*k/K),z) for k in range(K)]
for j in range(3):f+=[(j*K+k,j*K+(k+1)%K,(j+1)*K+(k+1)%K,(j+1)*K+k)[::-1] for k in range(K)]
mesh('rim',v,f,mat('stone',(.17,.17,.2),.8))
# lanterns on the rim, warm; low, so the view stays free
glow=mat('glow',(1,.62,.28),.5,7,(1,.55,.2));iron=mat('iron',(.02,.02,.025),.5)
for k in range(8):
    a=2*math.pi*(k+.5)/8;x,y=(R+.14)*math.cos(a),(R+.14)*math.sin(a)
    v=[];f=[];cone(v,f,x,y,.05,.05,.42,8,0,.035);cone(v,f,x,y,.47,.10,.03,8,0,.10);cone(v,f,x,y,.72,.13,.10,8);mesh('post',v,f,iron)
    v=[];f=[];cone(v,f,x,y,.50,.075,.22,8,0,.085);mesh('light',v,f,glow)
    l=D.lights.new('l','POINT');l.energy=9;l.color=(1,.6,.28);l.shadow_soft_size=.1;o=D.objects.new('l',l);o.location=(x*.93,y*.93,.62);s.collection.objects.link(o)
# pines on the near hills, a few cabins with lit windows
v=[];f=[];tv=[];tf=[];n=0
while n<620:
    r=random.uniform(27,105)**1;a=random.uniform(0,2*math.pi);x,y=r*math.cos(a),r*math.sin(a);z=height(x,y)
    if z<.9 or z>24 or noise.noise(Vector((x*.05,y*.05,9)))<-.12:continue
    h=random.uniform(3.2,6.8);t=random.uniform(0,6);cone(tv,tf,x,y,z-.3,.16,h*.3,5,t,.12)
    for j in range(3):cone(v,f,x,y,z+h*(.16+.24*j),h*(.25-.06*j),h*.42,7,t+j)
    n+=1
mesh('pines',v,f,[mat('p0',(.025,.085,.06)),mat('p1',(.035,.11,.075))],[(i//21)%2 for i in range(len(f))]);mesh('trunks',tv,tf,mat('trunk',(.07,.045,.03)))
for a in (.62,2.45,4.1):
    r=30
    while height(r*math.cos(a),r*math.sin(a))<1:r+=.5
    x,y=r*math.cos(a),r*math.sin(a);z=height(x,y)-.2;c,q=math.cos(a),math.sin(a);P=lambda p:(x+c*p[0]-q*p[1],y+q*p[0]+c*p[1],z+p[2])
    mesh('cabin',[P(p) for p in ((-1.6,-2,0),(1.6,-2,0),(1.6,2,0),(-1.6,2,0),(-1.6,-2,2),(1.6,-2,2),(1.6,2,2),(-1.6,2,2),(0,-2.3,3.4),(0,2.3,3.4),(-2,-2.3,1.8),(2,-2.3,1.8),(2,2.3,1.8),(-2,2.3,1.8))],
         [(0,1,5,4),(1,2,6,5),(2,3,7,6),(3,0,4,7),(4,5,8),(6,7,9),(10,8,9,13),(8,11,12,9)],[wood[0],mat('roof',(.10,.05,.05))],[0]*6+[1]*2)
    for w0 in (-1.2,.3):mesh('window',[P(p) for p in ((-1.63,w0,.8),(-1.63,w0+.9,.8),(-1.63,w0+.9,1.6),(-1.63,w0,1.6))],[(0,1,2,3)],glow)
# sky: dusk, brightest straight ahead (+Y), with stars above
wd=D.worlds.new('sky');s.world=wd;wd.use_nodes=True;t=wd.node_tree;t.nodes.clear();L=t.links.new
new=lambda k,**a:(lambda n:[setattr(n,i,j) for i,j in a.items()] and n or n)(t.nodes.new(k))
co=new('ShaderNodeTexCoord');sp=new('ShaderNodeSeparateXYZ');L(co.outputs['Generated'],sp.inputs[0])
ramp=new('ShaderNodeValToRGB');e=ramp.color_ramp.elements;e[0].position=0;e[0].color=(.10,.05,.10,1);e[1].position=1;e[1].color=(.004,.008,.035,1)
for p,c in ((.07,(1.0,.44,.20,1)),(.17,(.74,.25,.31,1)),(.32,(.25,.13,.37,1)),(.6,(.03,.042,.16,1))):q=e.new(p);q.color=c
L(sp.outputs[2],ramp.inputs[0])
ramp2=new('ShaderNodeValToRGB');e=ramp2.color_ramp.elements;e[0].position=0;e[0].color=(.05,.05,.13,1);e[1].position=1;e[1].color=(.004,.008,.035,1)
for p,c in ((.08,(.11,.10,.27,1)),(.3,(.045,.055,.19,1))):q=e.new(p);q.color=c
L(sp.outputs[2],ramp2.inputs[0]);mr=new('ShaderNodeMapRange');mr.inputs[1].default_value=-.7;mr.inputs[2].default_value=.9;L(sp.outputs[1],mr.inputs[0])
mix=new('ShaderNodeMix',data_type='RGBA');L(mr.outputs[0],mix.inputs['Factor']);L(ramp2.outputs[0],mix.inputs[6]);L(ramp.outputs[0],mix.inputs[7])
vo=new('ShaderNodeTexVoronoi');vo.inputs['Scale'].default_value=95;L(co.outputs['Generated'],vo.inputs['Vector'])
st=new('ShaderNodeMapRange');st.inputs[1].default_value=.0;st.inputs[2].default_value=.075;st.inputs[3].default_value=1;st.inputs[4].default_value=0;L(vo.outputs['Distance'],st.inputs[0])
wn=new('ShaderNodeSeparateColor');L(vo.outputs['Color'],wn.inputs[0]);pw=new('ShaderNodeMath',operation='POWER');pw.inputs[1].default_value=5;L(wn.outputs[0],pw.inputs[0])
up=new('ShaderNodeMapRange');up.inputs[1].default_value=.12;up.inputs[2].default_value=.5;L(sp.outputs[2],up.inputs[0])
m1=new('ShaderNodeMath',operation='MULTIPLY');L(st.outputs[0],m1.inputs[0]);L(pw.outputs[0],m1.inputs[1]);m2=new('ShaderNodeMath',operation='MULTIPLY');L(m1.outputs[0],m2.inputs[0]);L(up.outputs[0],m2.inputs[1])
add=new('ShaderNodeMix',data_type='RGBA',blend_type='ADD',clamp_factor=False);L(m2.outputs[0],add.inputs['Factor']);L(mix.outputs[2],add.inputs[6]);add.inputs[7].default_value=(2.2,2.3,2.6,1)
bg=new('ShaderNodeBackground');bg.inputs[1].default_value=1;L(add.outputs[2],bg.inputs[0]);wo=new('ShaderNodeOutputWorld');L(bg.outputs[0],wo.inputs[0])
# moon, and light from the glow
bpy.ops.mesh.primitive_uv_sphere_add(radius=11,location=(-150,250,150));bpy.context.object.data.materials.append(mat('moon',(1,.95,.85),1,1.6))
u=D.lights.new('sun','SUN');u.energy=.55;u.color=(1,.5,.32);u.angle=.12;o=D.objects.new('sun',u);o.rotation_euler=(math.radians(-80),0,0);s.collection.objects.link(o)
u=D.lights.new('moonlight','SUN');u.energy=.35;u.color=(.6,.7,1);u.angle=.05;o=D.objects.new('ml',u);o.rotation_euler=(math.radians(-45),math.radians(-28),0);s.collection.objects.link(o)
c=D.cameras.new('c');c.type='PANO'
for h in (c,getattr(c,'cycles',None)):
    try:h.panorama_type='EQUIRECTANGULAR';break
    except (AttributeError,TypeError):pass
o=D.objects.new('c',c);o.location=(0,0,1.6);o.rotation_euler=(math.pi/2,0,0);s.collection.objects.link(o);s.camera=o
s.render.engine='CYCLES';p=bpy.context.preferences.addons['cycles'].preferences;p.compute_device_type='OPTIX';p.get_devices()
for d in p.devices:d.use=d.type=='OPTIX'
s.cycles.device='GPU';s.cycles.samples=N;s.cycles.use_denoising=True;s.render.resolution_x=W;s.render.resolution_y=W//2;s.view_settings.view_transform='Standard'
s.render.image_settings.file_format='PNG';s.render.image_settings.color_mode='RGB';s.render.filepath=out;bpy.ops.render.render(write_still=True);print('DONE')
