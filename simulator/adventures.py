"""Adventures: Reserve cards, Travellers, tokens, Events and new attacks. Also deals the Kingdoms."""
import json,random,re,sys; from pathlib import Path; from collections import Counter; from concurrent.futures import ProcessPoolExecutor
import engine,players,rising_sun,plunder,combined; from combined import *
for m in re.finditer(r"\('(AD\d+)', '([^']+)', 'Adventures', (\d+), (\d+), (\w+), (\w+), (\w+), (\w+), (\w+), '([^']+)'\)",open(Path(__file__).parents[1]/'migrations/010_adventures.sql').read()):
  _,n,c,p,a,t,v,k,re_,kind=m.groups(); CARDS[n]=dict(set='Adventures',cost=int(c),pc=int(p),a=a=='TRUE',t=t=='TRUE',v=v=='TRUE',at=k=='TRUE',re=re_=='TRUE',kind=kind,debt=0)
AV=[n for n,d in CARDS.items() if d['set']=='Adventures']; AK=[n for n in AV if CARDS[n]['kind']=='Kingdom Card']; AEV=[n for n in AV if CARDS[n]['kind']=='Event']; UP=[n for n in AV if CARDS[n]['kind']=='Traveller']; assert (len(AK),len(AEV),len(UP))==(30,20,8)
NEXT={'Page':'Treasure Hunter','Treasure Hunter':'Warrior','Warrior':'Hero','Hero':'Champion','Peasant':'Soldier','Soldier':'Fugitive','Fugitive':'Disciple','Disciple':'Teacher'}
RES={'Coin of the Realm','Distant Lands','Duplicate','Guide','Ratcatcher','Royal Carriage','Teacher','Transmogrify','Wine Merchant'}; ATR={'Coin of the Realm','Relic','Treasure Trove'}; AA=set(AK+UP)-ATR
COIN.update({'Coin of the Realm':1,'Relic':2,'Treasure Trove':2}); rising_sun.TRE+=sorted(ATR); engine.DUR|={'Amulet','Bridge Troll','Caravan Guard','Dungeon','Gear','Haunted Woods','Hireling','Swamp Hag','Champion'}
engine.FIRST[:0]=['Lost City','Port','Champion']; engine.FIRST+=['Caravan Guard','Magpie','Royal Carriage','Guide','Ratcatcher','Transmogrify','Page','Treasure Hunter','Fugitive','Dungeon','Artificer','Raze']
engine.LAST[:0]=['Teacher','Disciple','Hireling','Warrior','Swamp Hag','Haunted Woods','Giant','Ranger','Gear','Hero','Soldier','Bridge Troll','Wine Merchant','Duplicate','Messenger']; engine.LAST+=['Peasant','Amulet','Miser','Distant Lands','Storyteller']; rising_sun.ORDER|=AA; assert AA<=set(engine.FIRST+engine.LAST)
R_=dict(village=['Port','Lost City'],cantrip=['Page','Caravan Guard','Dungeon','Guide','Magpie','Royal Carriage','Hireling'],draw=['Gear','Ranger','Storyteller'],attack=['Bridge Troll','Giant','Haunted Woods','Relic','Swamp Hag','Peasant'],trash=['Amulet','Ratcatcher','Raze','Transmogrify'],gainer=['Artificer','Duplicate','Messenger'],pay=['Miser','Wine Merchant'],money=['Coin of the Realm','Treasure Trove'],vp=['Distant Lands'])
AW={c:r for r,l in R_.items() for c in l}; assert set(AW)==set(AK); W.update(AW); rising_sun.W.update(AW); players.WHERE.update(AW)
AGAIN=set(rising_sun.PRACT)|{'Amulet','Artificer','Bridge Troll','Dungeon','Giant','Haunted Woods','Hireling','Lost City','Magpie','Messenger','Port','Ranger','Swamp Hag','Warrior','Hero','Soldier','Fugitive','Treasure Hunter','Page','Peasant'}; AGAIN-={'Riverboat','River Shrine','Native Village','Island','Blockade','Haven','Outpost'}
GOODS=['Smithy','Militia','Caravan','Moat','Village','Monument','Poacher','Workshop','Fishing Village','Amulet','Dungeon','Magpie','Port','Ranger','Messenger','Steward','Swindler','Bureaucrat','Page','Peasant','Ironworks']
GIVER={'Pathfinding':'PLUS_CARD','Lost Arts':'PLUS_ACTION','Seaway':'PLUS_BUY','Training':'PLUS_COIN','Ferry':'CHEAPER','Plan':'TRASHING'}
class Adv(Combo):
  def __init__(s,no,g,seed):
    s.tav={p:[] for p in NAMES}; s.up=Counter({c:5 for c in UP}); s.mc=set(); s.m1=set(); s.tk={p:{} for p in NAMES}; s.jo={p:True for p in NAMES}; s.hags=[]; s.woods=[]; s.nx={p:[] for p in NAMES}; s.hire=Counter(); s.heir={}; s.truth=[]; s.starts={}; s.fair=s.miss=s.nobuy=False; s.ex=s.nb=0; s.once=set(); s.col=g['col']; s.AE=[e for e in g['events'] if e in AEV]
    super().__init__(no,g,seed); s.E=[e for e in s.E if e not in AEV]
    if 'Port' in s.K: s.sup['Port']+=2; s.total+=2
    if not s.col: s.total-=s.sup.pop('Colony')+s.sup.pop('Platinum')
  def reset(s,p): super().reset(p); s.fair=s.miss=False; s.ex=s.nb=0; s.once=set()
  def own(s,p): return super().own(p)+Counter(s.tav[p])
  # endings without Colony
  def over(s): return s.sup['Province']<=0 or s.col and s.sup['Colony']<=0 or s.empty()>=4
  def ends(s,buy): l=s.sup.copy(); l.subtract(buy); return l['Province']<=0 or s.col and l['Colony']<=0 or sum(q<=0 for q in l.values())>=4
  def prog(s): return max(1-s.sup['Colony']/12 if s.col else 0,1-s.sup['Province']/15,s.empty()/4,(s.t-4)/22)
  def score(s,p,add=()): return super().score(p,add)+4*s.tav[p].count('Distant Lands')
  def done(s,p):
    super().done(p)
    for q in s.N: n=s.tav[q].count('Distant Lands'); s.vp[q]+=4*n; s.stats['Distant Lands scored']+=n
    if 'Colony' not in s.sup and s.why.startswith('Colonies'): s.why='Provinces ran out'
    key={q:(-s.vp[q],s.turns[q]) for q in s.N}; s.pl={q:1+sum(key[o]<key[q] for o in s.N) for q in s.N}; w=[q for q in s.N if s.pl[q]==1]; s.win=w[0] if len(w)==1 else None; return s
  # recording
  def flush(s):
    n=len(s.calls); super().flush()
    for _,a in s.calls[n:]:
      for e in a.get('events',()):
        if e.get('to_zone','')[:1]=='@': e['token']=e.pop('to_zone')[1:]
  def place(s,p,tok,pile,why): s.tk[p][tok]=(pile,why); s.ev(p,'TOKEN',pile,None,'@'+tok if why=='Teacher' else None,why); s.stats['token '+tok]+=1
  def minus(s,p,which,c):
    z=s.mc if which=='c' else s.m1
    if p not in z: z.add(p); s.ev(p,'TOKEN',c,None,None,c); s.stats['minus token '+c]+=1
  def draw(s,p,n,why):
    if n>0 and p in s.mc: s.mc.discard(p); n-=1; s.stats['drew one fewer']+=1
    super().draw(p,n,why)
  def cost(s,c):
    k=super().cost(c)
    if s.a: k-=s.inplay(s.a).count('Bridge Troll')+2*(s.tk[s.a].get('CHEAPER',(0,))[0]==c)
    return max(0,k)
  # mats
  def mat(s,p,i):
    if i in s.P[p]: s.P[p].remove(i); s.tav[p].append(i.c); s.ev(p,'SET_ASIDE',i.c,'IN_PLAY',None,i.c); s.stats['to mat '+i.c]+=1
  def call(s,p,c): s.tav[p].remove(c); i=I(c); i.off=p!=s.a; s.P[p].append(i); s.ev(p,'CALL',c); s.stats['call '+c]+=1; return i
  # gaining
  def gain(s,p,c,why,to=None,act='GAIN',frm='SUPPLY'):
    if s.fair and p==s.a and to is None and not s.green(c) and c not in('Curse','Copper') and (frm!='SUPPLY' or s.sup[c]>0): to='DECK_TOP'; s.stats['Travelling Fair topdeck']+=1
    k=s.cost(c)
    if not super().gain(p,c,why,to,act,frm): return False
    if 'Duplicate' in s.tav[p] and k<=6 and s.sup[c]>0 and not s.green(c) and c not in('Curse','Copper') and c not in DEBT and (k>=4 or s.prog()>.6) and s.safe(p,[c]):
      s.call(p,'Duplicate'); s.stats['Duplicate off turn']+=p!=s.a; s.gain(p,c,'Duplicate')
    return True
  def after(s,p,c):
    super().after(p,c)
    if c=='Lost City':
      for o in s.N:
        if o!=p: s.draw(o,1,c)
  def bought(s,p,c):
    s.nb+=1
    if c=='Port': s.gain(p,c,c)
    if c=='Messenger' and s.nb==1:
      y=s.pickgain(p,s.safe(p,s.upto(4)))
      if y and s.gain(p,y,c):
        for o in s.others(): s.gain(o,y,c)
        s.stats['Messenger gift']+=1
    if s.tk[p].get('TRASHING',(0,))[0]==c:
      j=[x for x in s.H[p] if s.junk(p,x)]
      if j: s.tr(p,s.least(j),'Plan'); s.stats['Plan trash']+=1
    for o,f in s.hags:
      if p in f and s.gain(p,'Curse','Swamp Hag'): s.truth.append((s.t,s.x,p,'Swamp Hag',o))
    w=sorted({o for o,f in s.woods if p in f})
    if w and s.H[p]:
      for x in sorted(s.H[p],key=s.worth): s.D[p].append(x); s.ev(p,'TOPDECK',x,'HAND',None,'Haunted Woods')
      s.H[p].clear(); s.truth.append((s.t,s.x,p,'Haunted Woods',w))
  # playing
  def hit(s,c):
    for o in s.others():
      while 'Caravan Guard' in s.H[o]: s.H[o].remove('Caravan Guard'); s.stats['Caravan Guard reaction']+=1; s.put(o,'Caravan Guard','HAND')
    l=super().hit(c); out=[o for o in l if 'Champion' not in s.inplay(o)]; s.stats['Champion block']+=len(l)-len(out); return out
  def play(s,p,c):
    if c=='Estate':
      x=s.heir[p]; s.H[p].remove(c); s.ac-=1; i=I(c); s.P[p].append(i); s.ev(p,'PLAY',c,'HAND'); s.ev(p,'PLAY',x,'SET_ASIDE',None,'Inheritance'); s.stats['Estate played']+=1; k=I(x); s.do(p,k); i.on=k.on; s.stats['Estate stays']+=k.on
    else: f=s.take(p,c,None); s.ac-=1; i=s.put(p,c,f)
    if 'Royal Carriage' in s.tav[p] and i in s.P[p] and c in AGAIN and (base(c)>=4 or s.prog()>.5):
      j=s.call(p,'Royal Carriage'); j.kids.append(i); s.hist.append((s.t,p,'Royal Carriage',c,2)); s.again(p,i,'Royal Carriage')
    if s.ac<=0 and 'Coin of the Realm' in s.tav[p] and super().act(p): s.call(p,'Coin of the Realm'); s.ac+=2
  def act(s,p):
    if p in s.heir and 'Estate' in s.H[p]:
      z=s.ac>1 or not any(A(x) for x in s.H[p])
      if z and s.useful(p,s.heir[p],False): return 'Estate'
    return super().act(p)
  def do(s,p,i):
    c=i.c
    if A(c) and not(s.T(c) and s.buying) or c=='Estate':
      n=s.inplay(p).count('Champion')-(c=='Champion'); 
      if p==s.a: s.ac+=max(0,n)
      for t,(pile,why) in list(s.tk[p].items()):
        if pile!=c: continue
        if t=='PLUS_CARD': s.draw(p,1,why); s.stats['+1 Card token used']+=1
        elif p==s.a: s.ac+=t=='PLUS_ACTION'; s.bu+=t=='PLUS_BUY'; s.co+=t=='PLUS_COIN'
    super().do(p,i)
  def core(s,p,i):
    if i.c in AA: s.np+=p==s.a; return s.adv(p,i)
    return super().core(p,i)
  def queue(s,p,i,f,*z): s.nx[p].append((i.c,f,z)); i.on=True
  def flip(s,p): s.jo[p]=not s.jo[p]; return s.jo[p]
  def amulet(s,p):
    j=[x for x in s.H[p] if s.junk(p,x)]
    if j: s.tr(p,s.least(j),'Amulet')
    elif s.prog()<.5 and s.sup['Silver']: s.gain(p,'Silver','Amulet')
    else: s.co+=1
  def dungeon(s,p):
    s.draw(p,2,'Dungeon')
    for _ in range(min(2,len(s.H[p]))): s.disc(p,s.least(s.H[p],True),'Dungeon')
  def movetok(s,p,l,why):
    n=s.own(p); o=s.opts(lambda z:A(z) and not s.T(z))
    if not o: return False
    if why=='Teacher': o=[z for z in o if z not in [q for q,_ in s.tk[p].values()]] or []
    o=[z for z in o if z not in DEBT]
    if not o: return False
    x=max(o,key=lambda z:(n[z]*(z not in RES),z in dict(s.plan[p]),base(z),z)); t=l[0]
    if s.tk[p].get(t,(0,))[0]==x: return False
    s.place(p,t,x,why); return True
  def adv(s,p,i):
    c=i.c; H=s.H[p]; d=lambda n:s.draw(p,n,c); foes=s.hit(c) if ATT(c) else []; junk=lambda:sorted([x for x in H if s.junk(p,x)],key=s.worth); me=p==s.a
    def g(a=0,co=0,b=0):
      if me: s.ac+=a; s.co+=co; s.bu+=b
    if c=='Amulet': s.amulet(p); s.queue(p,i,'amulet')
    elif c=='Artificer':
      g(1,1); d(1); l=[x for x in H if s.green(x) or x in('Curse','Copper')]; z=[(k,s.opts(lambda y:s.cost(y)==k and y not in('Curse','Copper','Estate'))) for k in range(len(l),1,-1)]; z=[(k,o) for k,o in z if s.safe(p,o)]
      if z:
        k,o=z[0]
        for x in sorted(l,key=s.worth)[:k]: s.disc(p,x,c)
        s.gain(p,s.pickgain(p,s.safe(p,o)),c,'DECK_TOP'); s.stats['Artificer gain']+=1
    elif c=='Bridge Troll': g(0,0,1); [s.minus(o,'$',c) for o in foes]; s.queue(p,i,'buy')
    elif c=='Caravan Guard': d(1); g(1); s.queue(p,i,'coin',1)
    elif c=='Dungeon': g(1); s.dungeon(p); s.queue(p,i,'dungeon')
    elif c=='Gear':
      d(2); l=sorted([x for x in H if not s.green(x) and x!='Curse'],key=s.worth)[::-1][:2] if not s.ac else sorted(H,key=s.worth)[:2] if len(H)>5 else []; bs=[s.aside(p,x,c) for x in l]
      if bs: s.queue(p,i,'fetch',bs)
    elif c=='Giant':
      if s.flip(p):
        g(0,5); s.stats['Giant attack']+=1
        for o in foes:
          for x in s.look(o,1):
            s.ev(o,'REVEAL',x,'DECK',None,c)
            if 3<=s.cost(x)<=6 and x not in DEBT: s.away(o,x,'TRASH',c)
            else: s.away(o,x,'DISCARD',c); s.gain(o,'Curse',c)
      else: g(0,1)
    elif c in('Guide','Ratcatcher'): d(1); g(1); s.mat(p,i)
    elif c in('Distant Lands','Duplicate','Teacher'): s.mat(p,i)
    elif c in('Royal Carriage','Transmogrify'): g(1); s.mat(p,i)
    elif c=='Wine Merchant': g(0,4,1); s.mat(p,i)
    elif c=='Haunted Woods': s.woods.append((p,set(foes))); s.queue(p,i,'draw',3)
    elif c=='Swamp Hag': s.hags.append((p,set(foes))); s.queue(p,i,'coin',3)
    elif c=='Hireling': i.perm=True; s.hire[p]+=1
    elif c=='Lost City': g(2); d(2)
    elif c=='Magpie':
      d(1); g(1)
      for x in s.look(p,1):
        t=s.T(x); (H if t else s.D[p]).append(x); s.ev(p,'REVEAL',x,'DECK','HAND' if t else 'DECK_TOP',c)
        if (A(x) or V(x)) and s.sup[c]>0: s.gain(p,c,c); s.stats['Magpie gain']+=1
    elif c=='Messenger': g(0,2,1)
    elif c=='Miser':
      if 'Copper' in H and s.tav[p].count('Copper')<4: H.remove('Copper'); s.tav[p].append('Copper'); s.ev(p,'SET_ASIDE','Copper','HAND',None,c)
      else: g(0,s.tav[p].count('Copper')); s.stats['Miser pays']+=1
    elif c=='Page': d(1); g(1)
    elif c=='Peasant': g(0,1,1)
    elif c=='Port': d(1); g(2)
    elif c=='Ranger': g(0,0,1); d(5) if s.flip(p) else None
    elif c=='Raze':
      g(1); j=junk(); x=next((x for x in j if s.cost(x)>0),None)
      if x: k=s.cost(x); s.tr(p,x,c)
      elif j: k=s.cost(j[0]); s.tr(p,j[0],c)
      elif i in s.P[p]: k=s.cost(c); s.P[p].remove(i); s.trash.append(c); s.ev(p,'TRASH',c,'IN_PLAY',None,c)
      else: k=0
      l=s.look(p,k)
      if l: x=max(sorted(l),key=s.worth); l.remove(x); H.append(x); s.ev(p,'DRAW',x,'DECK',None,c)
      for x in l: s.away(p,x,'DISCARD',c)
    elif c=='Storyteller':
      g(1,1); n=0
      for x in ('Gold','Silver','Copper'):
        while x in H and n<3: H.remove(x); n+=1; s.put(p,x,'HAND',c)
      k,s.co=s.co,0; d(k); s.stats['Storyteller cards']+=k
    elif c=='Treasure Hunter': g(1,1); [s.gain(p,'Silver',c) for _ in s.lastg[s.N[s.N.index(p)-1]]]
    elif c=='Warrior':
      d(2)
      for _ in range(sum(x in NEXT or x in('Champion','Teacher') for x in s.inplay(p))):
        for o in foes:
          for x in s.look(o,1): s.away(o,x,'DISCARD',c); z=s.cost(x) in(3,4) and x not in DEBT and x in s.X[o]; z and (s.X[o].remove(x),s.trash.append(x),s.ev(o,'TRASH',x,'DISCARD',None,c)); s.stats['Warrior trash']+=bool(z)
    elif c=='Hero':
      g(0,2); o=s.safe(p,s.opts(lambda z:s.T(z) and z!='Curse'))
      if o: s.gain(p,max(o,key=lambda z:(COIN[z],base(z))),c)
    elif c=='Champion': g(1); i.perm=True
    elif c=='Soldier':
      g(0,2+max(0,sum(ATT(x) for x in s.inplay(p))-1))
      for o in foes:
        if len(s.H[o])>=4: s.disc(o,s.least(s.H[o],True),c)
    elif c=='Fugitive': d(2); g(1); H and s.disc(p,s.least(H,True),c)
    elif c=='Disciple':
      l=[x for x in s.avail(p) if x in AGAIN and s.useful(p,x,x in H)]
      if l:
        x=max(sorted(l),key=lambda x:(base(x),x)); k=s.put(p,x,s.take(p,x,c),c); i.kids.append(k); s.again(p,k,c); s.hist.append((s.t,p,c,x,2))
        if s.sup[x]>0 and s.safe(p,[x]): s.gain(p,x,c)
    else: raise SystemExit('no rule '+c)
  def treasure(s,p,i):
    c=i.c
    if c not in ATR: return super().treasure(p,i)
    s.co+=COIN[c]
    if c=='Coin of the Realm': s.mat(p,i)
    elif c=='Relic': [s.minus(o,'c',c) for o in s.hit(c)]
    else: s.gain(p,'Gold',c); s.gain(p,'Copper',c)
  def useful(s,p,c,held=True):
    if c not in AA: return super().useful(p,c,held)
    H=s.H[p][:]; held and H.remove(c)
    if c=='Storyteller': return sum(x in('Copper','Silver','Gold') for x in H)+s.co>=2 and s.est(p)<8
    if c=='Disciple': return any(x in AGAIN for x in H if A(x))
    if c=='Raze': return any(s.junk(p,x) for x in H)
    return True
  # turn
  def start(s,p):
    s.hags=[z for z in s.hags if z[0]!=p]; s.woods=[z for z in s.woods if z[0]!=p]; jobs,s.nx[p]=s.nx[p],[]; super().start(p); H=s.H[p]
    for c,f,z in jobs:
      if f=='amulet': s.amulet(p)
      elif f=='buy': s.bu+=1
      elif f=='coin': s.co+=z[0]
      elif f=='draw': s.draw(p,z[0],c)
      elif f=='dungeon': s.dungeon(p)
      elif f=='fetch': [s.fetch(p,b) for b in z[0]]
    for _ in range(s.hire[p]): s.draw(p,1,'Hireling'); s.stats['Hireling card']+=1
    t=s.tav[p]
    if 'Teacher' in t and s.r.random()<.8:
      l=[x for x in('PLUS_CARD','PLUS_ACTION','PLUS_COIN','PLUS_BUY') if x not in s.tk[p]] or ['PLUS_CARD']
      n=s.own(p); used=[q for q,_ in s.tk[p].values()]
      if any(A(z) and z not in used and z not in DEBT for z in s.sup if s.sup[z]>0): s.call(p,'Teacher'); s.movetok(p,l,'Teacher')
    while 'Ratcatcher' in t and any(s.junk(p,x) for x in H): s.call(p,'Ratcatcher'); s.tr(p,s.least([x for x in H if s.junk(p,x)]),'Ratcatcher')
    if 'Transmogrify' in t and H:
      j=[x for x in H if s.junk(p,x)]; x=s.least(j or H); k=s.cost(x); o=s.safe(p,s.opts(lambda z:s.cost(z)<=k+1 and z not in('Curse','Copper')))
      if o and (j or k<5): s.call(p,'Transmogrify'); s.tr(p,x,'Transmogrify'); s.gain(p,s.pickgain(p,o),'Transmogrify','HAND')
    if 'Guide' in t and sum(s.green(x) or x in('Curse','Copper') for x in H)>=4:
      s.call(p,'Guide'); [s.disc(p,x,'Guide') for x in H[:]]; s.draw(p,5,'Guide')
  def junk(s,p,c): return False if c=='Estate' and p in s.heir else super().junk(p,c)
  def advevent(s,p,w):
    H=s.H[p]; co=s.co; g=s.prog(); r=s.r.random; k=s.cost(w) if w else 0; inp=s.inplay(p); j=[x for x in H if s.junk(p,x)]; left=lambda e:co-base(e)
    if s.over() or w in('Colony','Province','Platinum'): return None
    for e in s.r.sample(s.AE,len(s.AE)):
      if co<base(e) or e in s.once: continue
      if s.nobuy and e in('Save','Travelling Fair','Scouting Party','Borrow'): continue
      if e=='Alms' and k<=4 and not any(s.T(x) for x in inp): return e
      if e=='Borrow' and p not in s.mc and co in(4,5,7,10) and r()<.6: return e
      if e=='Quest' and (any(ATT(x) for x in H) or H.count('Curse')>=2 or len(H)>=6) and k<6: return e
      if e=='Save' and k<=left(e) and any(A(x) or s.T(x) and COIN[x]>1 for x in H): return e
      if e=='Scouting Party' and k<=left(e) and r()<.5: return e
      if e=='Travelling Fair' and k<=left(e) and w and not s.green(w): return e
      if e=='Bonfire' and k<=4 and sum(s.junk(p,i.c) for i in s.P[p] if not i.stays(s.P[p]))>=2: return e
      if e=='Expedition' and k<=4 and r()<.7: return e
      if e in GIVER and k<=max(5,base(e)-1) and g<.75 and GIVER[e] not in s.tk[p] and r()<.8: return e
      if e=='Mission' and not s.x and not s.outp and not s.jour and k<=5 and r()<.7: return e
      if e=='Pilgrimage' and k<=5 and g<.8 and len({x for x in inp if s.sup[x]>0 and base(x)>=3})>=2: return e
      if e=='Ball' and k<=5 and g<.7 and r()<.6: return e
      if e=='Raid' and inp.count('Silver')>=2 and k<6: return e
      if e=='Trade' and len(j)>=2 and k<6: return e
      if e=='Inheritance' and p not in s.heir and not s.x and g<.7 and s.goods(): return e
  def goods(s): return [x for x in GOODS if s.sup[x]>0 and s.cost(x)<=4 and base(x)<=4]
  def pickevent(s,p,w):
    e=s.advevent(p,w)
    if e: return e
    e=super().pickevent(p,w)
    if e=='Continue' and not s.opts(lambda z:A(z) and not s.T(z) and not ATT(z) and s.cost(z)<=4): return None
    return None if e=='Journey' and s.miss or s.nobuy and e in('Deliver','Mirror','Rush','Avoid','Bury') else e
  def event(s,p,e):
    s.nb+=1
    if e not in AEV: return super().event(p,e)
    H=s.H[p]; s.ev(p,'BUY',e); s.bu-=1; s.co-=base(e); s.once.add(e); s.stats['event '+e]+=1; s.evs.append((s.t,p,e)); assert s.co>=0
    pick=lambda o:s.pickgain(p,s.safe(p,o)) if s.safe(p,o) else None
    if e=='Alms': y=pick(s.upto(4)); y and s.gain(p,y,e)
    elif e=='Borrow': s.bu+=1; s.minus(p,'c',e); s.co+=1
    elif e=='Quest':
      a=[x for x in H if ATT(x)]; l=[min(sorted(a),key=base)] if a else ['Curse']*2 if H.count('Curse')>=2 else sorted(H,key=s.worth)[:6]; [s.disc(p,x,e) for x in l]; s.gain(p,'Gold',e)
    elif e=='Save': s.bu+=1; x=max(sorted(x for x in H if A(x) or s.T(x)),key=s.worth); s.endhand.append((p,s.aside(p,x,e)))
    elif e=='Scouting Party': s.bu+=1; l=sorted(s.look(p,5),key=lambda x:(s.green(x) or x=='Curse',-s.worth(x))); [s.away(p,x,'DISCARD',e) for x in l[-3:]]; s.back(p,l[:-3],e)
    elif e=='Travelling Fair': s.bu+=2; s.fair=True
    elif e=='Bonfire':
      for i in sorted([i for i in s.P[p] if s.junk(p,i.c) and not i.stays(s.P[p])],key=lambda i:s.worth(i.c))[:2]: s.P[p].remove(i); s.trash.append(i.c); s.ev(p,'TRASH',i.c,'IN_PLAY',None,e)
    elif e=='Expedition': s.ex+=2; s.once.discard(e)
    elif e in GIVER:
      if e=='Seaway':
        y=pick([x for x in s.upto(4) if A(x) and not s.T(x)])
        if y and s.gain(p,y,e): s.place(p,'PLUS_BUY',y,e)
      else: s.movetok(p,[GIVER[e]],e)
    elif e=='Mission': s.miss=True
    elif e=='Pilgrimage':
      if s.flip(p):
        for x in sorted({x for x in s.inplay(p) if s.sup[x]>0},key=lambda x:(-s.worth(x),x))[:3]:
          if s.safe(p,[x]): s.gain(p,x,e); s.stats['Pilgrimage copies']+=1
    elif e=='Ball':
      s.minus(p,'$',e)
      for _ in range(2): y=pick(s.upto(4)); y and s.gain(p,y,e)
    elif e=='Raid': [s.gain(p,'Silver',e) for _ in range(s.inplay(p).count('Silver'))]; [s.minus(o,'c',e) for o in s.others()]
    elif e=='Trade':
      l=sorted([x for x in H if s.junk(p,x)],key=s.worth)[:2]; [s.tr(p,x,e) for x in l]; [s.gain(p,'Silver',e) for _ in l]
    elif e=='Inheritance': x=s.goods()[0]; s.sup[x]-=1; s.total-=1; s.heir[p]=x; s.place(p,'ESTATE',x,e)
  def phases(s,p):
    super().phases(p)
    if p in s.m1 and s.co>0: s.co-=1; s.m1.discard(p)
  def turn(s,p,x=0):
    s.starts[s.t,p,x]=dict(Counter(s.inplay(p))); miss=s.nobuy=x and s.nobuy
    s.reset(p); s.x=x; s.avoid=0; H=s.H[p]; s.turns[p]+=not x
    if H: s.calls.append(['log_starting_hand',dict(player_identifier=p,turn_number=s.t,hand=dict(Counter(H)),**s.ctx())])
    if s.t==1 and not x and p==s.N[0]:
      for q in s.inh: s.ev(q,'GAIN',s.tt['Inherited'],'SUPPLY',None,'Inherited'); s.ev(q,'RETURN',s.inh[q],None,None,'Inherited')
    s.start(p); s.phases(p)
    while s.bu>0 and not s.debt[p]:
      f=None if s.nobuy else s.finisher(p)
      if f: c=f[0]; s.closer='on purpose'
      else:
        c=None if s.nobuy else s.want(p,s.buyable(p)); e=s.pickevent(p,c)
        if e: s.event(p,e); s.pay(p); continue
        if s.nobuy: break
        if c not in('Colony','Province','Platinum'): c=s.debtbuy(p) or c
        if s.shr and not s.bg and c and c not in DEBT and s.cost(c)<=4: break
      if not c: break
      s.bu-=1; s.co-=s.cost(c); s.debt[p]+=DEBT.get(c,0); assert s.co>=0; s.gain(p,c,None,None,'BUY'); s.bought(p,c); s.pay(p)
    while s.co>=2 and 'Wine Merchant' in s.tav[p]: s.tav[p].remove('Wine Merchant'); s.X[p].append('Wine Merchant'); s.ev(p,'DISCARD','Wine Merchant','SET_ASIDE',None,'Wine Merchant'); s.stats['Wine Merchant back']+=1
    if not s.greened:
      for i in [i for i in s.P[p] if i.c=='Treasury']: s.P[p].remove(i); s.D[p].append('Treasury'); s.ev(p,'TOPDECK','Treasury','IN_PLAY','DECK_TOP','Treasury')
    s.buying=False
    if not s.bg:
      for _ in range(s.shr):
        o=s.opts(lambda z:s.cost(z)<=4 and z!='Curse'); c=s.pickgain(p,s.safe(p,o) or o)
        if c: s.gain(p,c,'River Shrine')
    f=s.tt.get('Friendly')
    if f in H and s.sup[f]>0 and s.own(p)[f]<6 and s.safe(p,[f]): s.tick('Friendly'); s.disc(p,f,'Friendly'); s.gain(p,f,'Friendly')
    f=s.tt.get('Patient')
    while f in H: s.tick('Patient'); s.aside(p,f,'Patient')
    if s.act_on('Biding Time'):
      for c in H[:]: s.aside(p,c,'Biding Time')
    if s.five:
      for i in s.tasks: s.later(p,i,'task')
    for c,n in Counter(H).items(): s.ev(p,'CLEANUP',c,'HAND',None,None,n)
    back=[]
    if not s.jour:
      for _ in range(s.trick):
        l=[i for i in s.P[p] if s.T(i.c) and not i.stays(s.P[p])]
        if l: i=max(l,key=lambda i:(COIN[i.c],i.c)); s.P[p].remove(i); s.endhand.append((p,s.aside(p,i.c,'Trickster','IN_PLAY')))
      for i in [i for i in s.P[p] if i.c in NEXT and not i.stays(s.P[p])]:
        n=NEXT[i.c]
        if s.up[n]>0 and (i.c in s.sup or i.c in UP) and s.r.random()<.93:
          s.P[p].remove(i); s.ev(p,'RETURN',i.c,'IN_PLAY',None,i.c); s.ev(p,'EXCHANGE',n,'NON_SUPPLY',None,i.c); s.up[n]-=1; s.X[p].append(n); s.stats['exchange '+n]+=1
          if i.c in UP: s.up[i.c]+=1
          else: s.sup[i.c]+=1; s.total+=1
    stay=[i for i in s.P[p] if s.jour or i.stays(s.P[p])]
    for c,n in Counter(i.c for i in stay).items(): s.ev(p,'STAY_IN_PLAY',c,None,None,None,n)
    s.X[p]+=H[:]; H.clear(); s.leave(p,[i for i in s.P[p] if i not in stay],back); s.P[p]=stay; s.lastg[p]=s.mygains
    for o in s.others(): l=[i for i in s.P[o] if (i.off or i.kids) and not i.stays(s.P[o])]; s.P[o]=[i for i in s.P[o] if i not in l]; s.leave(o,l,back)
    extra=s.outp or s.jour or s.miss; s.nobuy=s.miss and not s.outp and not s.jour; s.stats['Mission turn']+=s.nobuy; s.br=s.qr=0; n=(3 if s.outp else 5)+s.ex
    if p in s.mc: s.mc.discard(p); n-=1
    H+=[c for c in (s.pop(p) for _ in range(n)) if c]
    for o,b in s.endhand: s.fetch(o,b)
    for o,b in back: s.B[o]=[y for y in s.B[o] if y is not b]; s.D[o].append(b[1]); s.tick('Tireless'); s.ev(o,'TOPDECK',b[1],'SET_ASIDE','DECK_TOP','Tireless')
    s.endhand=[]; s.flush(); own=sum(sum(s.own(q).values()) for q in s.N); assert sum(s.sup.values())+len(s.trash)+own==s.total,'cards do not add up'; assert min(s.sup.values())>=0 and min(s.up.values())>=0,'negative pile'
    return extra
def play(a):
  no,g,seed=a; off(); random.seed(seed)
  for k in range(20):
    sd=seed+k*100000; s=Adv(no,g,sd)
    try: s=s.run()
    finally: off()
    if s: break
  else: return None
  sets=sorted({CARDS[c]['set'] for c in g['kingdom']+g['events']+list(g['traits'])}|({'Rising Sun'} if g['prophecy'] else set())); st=', '.join(f'{p} {s.strat[p]}' for p in s.N)
  return dict(start=dict(player_names=s.N,uses_platinum_colony=s.col,expansion_set=' + '.join(sets),test_game=True,notes=f'SIMULATED game {no+1}, seed {sd}; not observed real play. Strategies: {st}. Ended on turn {s.t}: {s.why}.'),
    setup=dict(kingdom_cards=g['kingdom']+list(g['traits'])+g['events']+([s.pro] if s.pro else []),**({'trait_piles':g['traits']} if g['traits'] else {}),**({'riverboat_card':g['boat']} if g.get('boat') else {})),calls=s.calls,finish=dict(winner_identifier=s.win,final_scores=s.vp,placements=s.pl,final_decks=s.decks),
    truth=dict(mats={p:dict(Counter(s.tav[p])) for p in s.N},tokens={p:{t:v[0] for t,v in s.tk[p].items()} for p in s.N},journey=s.jo,owners=s.truth,starts=[[*k,v] for k,v in s.starts.items()],hist=s.hist),stats={k:v for k,v in s.stats.items() if v},why=s.why,t=s.t,col=s.col)
def deal(seed,n):
  "Kingdoms of 10: four or five Adventures cards, the rest from the other sets in turn, and two Events or Traits (at least one from Adventures)."
  r=random.Random(seed); rest=sorted(set(OLD+PL+RSK)); bag={}
  def take(name,cs,k,ok=lambda c:True):
    out=[]
    while len(out)<k:
      b=bag.setdefault(name,[])
      if not any(ok(c) and c not in out for c in b): b+=r.sample(cs,len(cs))
      c=next(c for c in b if ok(c) and c not in out); b.remove(c); out.append(c)
    return out
  bad=lambda k:bool({'Throne Room',KC}&set(k) and players.conflicts(k)) or len(set(k)&{'Shaman','Lurker'})>1 or len(set(k)&{'Tiara',"King's Cache"})>1
  boats=[c for c in ['Trickster','Pilgrim','First Mate','Wealthy Village','Laboratory','Witch','Festival','Market','Council Room'] if base(c)==5]; out=[]
  for j in range(n):
    for tries in range(9999):
      if tries%50==49: bag['adv']+=r.sample(AK,len(AK)); bag['rest']+=r.sample(rest,len(rest))
      q=4+r.randrange(2); a=take('adv',AK,q); b=take('rest',rest,10-q); k=a+b
      if not bad(k) and any(W[c]=='village' for c in k) and sum(W[c]=='attack' for c in k)<=4: break
      bag['adv'][:0]=a; bag['rest']+=b; r.shuffle(bag['adv']); r.shuffle(bag['rest'])
    g=dict(kingdom=k,events=[],traits={},prophecy=None,col=True)
    L=take('ev',AEV,1)+(take('ev',AEV,1) if r.random()<.5 else take('land',PEV+TRAITS+SEV,1))
    if len(set(L))<2: L=L[:1]
    if 'Inheritance' in L: L=[x for x in L if x!='Inherited']
    piles=[c for c in k if (A(c) or CARDS[c]['t']) and not V(c) and c not in RES and c not in NEXT]; r.shuffle(piles)
    for t in L:
      if t not in TRAITS: g['events'].append(t); continue
      c=next((c for c in piles if (t!='Patient' or A(c)) and (t not in('Friendly','Inherited') or c!='Siren') and not(t=='Tireless' and c in DUR) and not(t=='Reckless' and c in('Throne Room',KC,'Tiara',"King's Cache",'Rice','Aristocrat','Daimyo','Flagship','Riverboat','Hireling','Storyteller'))),None)
      if c: g['traits'][t]=c; piles.remove(c)
    if set(k)&OMENS: g['prophecy']=take('pro',PROPH,1)[0]
    if g['prophecy']=='Approaching Army': g['kingdom']=k=k+[r.choice([c for c in rest if ATT(c) and c not in k and not bad(k+[c]) and c not in OMENS])]
    if 'Riverboat' in k: g['boat']=r.choice([c for c in boats if c not in k])
    if g['prophecy']=='Divine Wind':
      while True:
        w=r.sample([c for c in rest+AK if c not in k and c not in('Riverboat','Port',g.get('boat'))],10)
        if any(W[c]=='village' for c in w) and not bad(k+w): break
      g['wind']=w
    out.append(g)
  return out
Adv.lookev=True
def one(a):
  import signal,traceback
  def late(*_): raise TimeoutError('game took over 12 s')
  signal.signal(signal.SIGALRM,late); signal.alarm(12)
  try: return play(a)
  except BaseException as e: return repr(e)+traceback.format_exc()[-1500:]
  finally: signal.alarm(0)
