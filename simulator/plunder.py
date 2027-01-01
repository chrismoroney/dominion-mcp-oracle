"""Plunder Events and Traits."""
import json,random,sys; from collections import Counter; from concurrent.futures import ProcessPoolExecutor
import engine,players; from players import *
NAMES=engine.NAMES; CARDS['Journey']['cost']=CARDS['Maelstrom']['cost']=4
EVENTS=sorted(n for n,d in C2.items() if d['set']=='Plunder' and d['kind']=='Event'); TRAITS=sorted(n for n,d in C2.items() if d['set']=='Plunder' and d['kind']=='Trait'); assert len(EVENTS)==len(TRAITS)==15 and len(PL)==40
ENDDRAW={'Deliver','Cage','Puzzle Box','Trickster'}
class Plun(Smart):
  SNAP=False
  def __init__(s,no,g,seed):
    s.g=g; s.tt=g['traits']; s.E=g['events']; s.pile={c:t for t,c in s.tt.items()}; s.snaps=[]; s.avoid=0; s.a=None; s.inh={}; s.deliver=False; s.mirror=s.rush=0; s.done_ev=set(); s.evs=[]
    super().__init__(no,g['kingdom'],seed)
    if 'Inherited' in s.tt:
      c=s.tt['Inherited']
      for p in s.N:
        l=s.D[p]+s.H[p]; x='Copper' if s.r.random()<.5 else 'Estate'; l.remove(x); l.append(c); s.sup[c]-=1; s.inh[p]=x
        if x=='Copper': s.sup[x]+=1
        else: s.total-=1
        s.r.shuffle(l); s.H[p]=l[:5]; s.D[p]=l[5:]
      s.stats['trait Inherited']+=5
  is_=lambda s,c,t:s.pile.get(c)==t
  def reset(s,p): super().reset(p); s.deliver=False; s.mirror=s.rush=0; s.done_ev=set(); s.jour=False; s.five=False
  def tick(s,t): s.stats['trait '+t]+=1
  def pop(s,p):
    if not s.D[p]:
      l,s.X[p]=s.X[p],[]
      if p==s.a and s.avoid:
        j=sorted([x for x in l if s.green(x) or x in('Curse','Copper')],key=s.worth)[:3*s.avoid]; s.avoid=0
        for x in j: l.remove(x)
        s.X[p]=j; s.stats['Avoid kept cards out']+=bool(j)
      s.r.shuffle(l); f=s.tt.get('Fated')
      if f in l: l=[x for x in l if x!=f]+[x for x in l if x==f]; s.tick('Fated')
      s.D[p]=l
    return s.D[p].pop() if s.D[p] else None
  def cost(s,c): return max(0,super().cost(c)-s.is_(c,'Cheap'))
  # --- gaining
  def aside_gain(s,p,label): s.endhand.append((p,s.lab(p,label)))
  def lab(s,p,label,c=None): b=next(b for b in s.B[p][::-1] if b[0]=='Blockade' and len(b)==2 and (c is None or b[1]==c)); b[0]=label; return b
  def gain(s,p,c,why,to=None,act='GAIN',frm='SUPPLY'):
    if frm=='SUPPLY' and s.sup[c]<=0: return False
    lab=None
    if to!='SET_ASIDE':
      if s.is_(c,'Hasty') and frm in('SUPPLY','TRASH'): lab='Hasty'
      elif s.deliver and p==s.a: lab='Deliver'
    if lab: to='SET_ASIDE'; s.want_lab=(p,c,lab)
    if lab=='Hasty': s.tick('Hasty')
    ok=super().gain(p,c,why,to,act,frm); return ok
  def ev(s,p,a,c,frm=None,to=None,why=None,n=1):
    super().ev(p,a,c,frm,to,why,n); w=getattr(s,'want_lab',None)
    if w and to=='SET_ASIDE' and a in('BUY','GAIN') and (p,c)==w[:2]:   # label it at once, before anything the gain sets off
      s.want_lab=None; b=s.lab(p,w[2],c)
      if w[2]=='Deliver': s.endhand.append((p,b)); s.stats['Delivered']+=1
  def loot(s,p,why,to=None):
    if not s.lootpile: return
    if s.deliver and p==s.a:
      c=s.lootpile.pop(); s.total+=1; b=['Deliver',c]; s.B[p].append(b); s.endhand.append((p,b)); s.ev(p,'GAIN',c,'NON_SUPPLY','SET_ASIDE',why); s.stats['Loot gained']+=1; s.stats['Delivered']+=1; s.after(p,c); return c
    return super().loot(p,why,to)
  def after(s,p,c):
    me=p==s.a; H=s.H[p]; t=s.pile.get(c)
    if me and s.cost(c)==5: s.five=True
    super().after(p,c)
    if t=='Cursed': s.tick(t); s.stats['Cursed off turn']+=not me; s.loot(p,t); s.gain(p,'Curse',t)
    elif t=='Rich': s.tick(t); s.stats['Rich off turn']+=not me; s.gain(p,'Silver',t)
    elif t=='Nearby': s.tick(t); s.bu+=me
    elif t=='Pious':
      j=[x for x in H if s.junk(p,x)]
      if j: s.tick(t); s.tr(p,s.least(j),t)
    if c=='Province' and 'Fawning' in s.tt: s.tick('Fawning'); s.gain(p,s.tt['Fawning'],'Fawning')
    if me and A(c) and c in CARDS:
      if s.rush:
        s.rush-=1
        if c in s.X[p]: s.X[p].remove(c); s.stats['Rush plays']+=1; s.put(p,c,'DISCARD','Rush')
      if s.mirror:
        n,s.mirror=s.mirror,0
        for _ in range(n):
          if c in s.sup and s.sup[c]>0: s.stats['Mirror copies']+=1; s.gain(p,c,'Mirror')
  # --- playing
  def do(s,p,i):
    c=i.c; act=A(c); mine=act and p==s.a; hv,b=0,s.co; fl=[]
    if mine:
      hv,s.hv=s.hv,0
      if c!='Flagship': fl=s.fire(p,'Flagship')
    for n in range(1+s.is_(c,'Reckless')):
      if n: s.tick('Reckless'); s.np-=mine
      s.new(p,i) if c in NEW else engine.Game.do(s,p,i)
    if mine and hv and s.co>b: s.co+=hv; s.stats['Harbor Village coin']+=hv
    for w in fl: w[1].kids.append(i); s.stats['Flagship repeats']+=1; s.hist.append((s.t,p,'Flagship',c,2)); s.again(p,i,'Flagship')
    if act and any(p in h for _,h in s.frig):
      while len(s.H[p])>4: s.disc(p,s.least(s.H[p],True),'Frigate'); s.stats['Frigate discard']+=1; s.stats['Frigate discard off turn']+=p!=s.a
    if s.is_(c,'Inspiring') and p==s.a:
      l=[x for x in s.H[p] if A(x) and x not in s.inplay(p) and s.useful(p,x)]
      if l: x=max(sorted(l),key=base); s.H[p].remove(x); s.tick('Inspiring'); s.put(p,x,'HAND','Inspiring')
  # --- turn
  def start(s,p):
    l=[b for b in s.B[p] if b[0] in('Hasty','Patient','Prepare')]; H=s.H[p]; super().start(p)
    for b in sorted(l,key=lambda b:not A(b[1])):
      s.B[p]=[y for y in s.B[p] if y is not b]; w,x=b
      if A(x) or s.T(x): s.stats[w+' plays']+=1; s.put(p,x,'SET_ASIDE',w)
      else: s.X[p].append(x); s.ev(p,'DISCARD',x,'SET_ASIDE',None,w)
    y=s.tt.get('Shy')
    if y in H: s.tick('Shy'); s.disc(p,y,'Shy'); s.draw(p,2,'Shy')
  def pickevent(s,p,w):
    H=s.H[p]; co=s.co; g=s.prog(); j=[x for x in H if s.junk(p,x)]; r=s.r.random; k=s.cost(w) if w else 0; left=lambda e:co-base(e)
    if s.over() or w in('Colony','Platinum'): return None
    more=lambda e:s.bu>=1 and w and k<=left(e)
    for e in s.E:
      if co<base(e): continue
      if e=='Invasion' and co>=10 and g<.85: return e
      if e=='Prosper' and co>=10 and w!='Province': return e
      if w=='Province': continue
      if e=='Looting' and g<.8 and co>=6: return e
      if e in s.done_ev: continue
      if e=='Launch' and any(A(x) and s.useful(p,x) for x in H) and k<=max(4,left(e)): return e
      if e=='Journey' and not s.x and not s.outp and k<=5 and r()<.6: return e
      if e=='Peril' and any(A(x) and base(x)<=4 for x in H) and k<6 and g<.8: return e
      if e=='Foray' and len(set(H))>=3 and k<6 and g<.85: return e
      if e=='Prepare' and sum(1 for x in H if A(x))>=1 and k<=5: return e
      if e=='Maelstrom' and len(j)>=2 and k<=5: return e
      if e=='Scrounge' and k<=4 and g<.8 and ('Estate' in s.trash or j): return e
      if e=='Mirror' and w and A(w) and more(e) and s.sup[w]>1 and w in s.sup: return e
      if e=='Rush' and w and A(w) and more(e) and s.useful(p,w,False): return e
      if e=='Deliver' and more(e) and r()<.7: return e
      if e=='Avoid' and more(e) and len(s.D[p])<5 and r()<.8: return e
      if e=='Bury' and more(e) and any(s.green(x) or x=='Curse' for x in s.X[p]): return e
  def event(s,p,e):
    H=s.H[p]; s.ev(p,'BUY',e); s.bu-=1; s.co-=base(e); s.done_ev.add(e); s.stats['event '+e]+=1; s.evs.append((s.t,p,e)); assert s.co>=0; junk=lambda:sorted([x for x in H if s.junk(p,x)],key=s.worth); fight=lambda:s.others()
    if e in('Avoid','Bury','Deliver','Mirror','Rush'): s.bu+=1
    if e=='Avoid': s.avoid+=1
    elif e=='Bury': 
      l=sorted(s.X[p],key=lambda x:(not s.green(x) and x!='Curse',s.worth(x)))
      if l: x=l[0]; s.X[p].remove(x); s.D[p].insert(0,x); s.ev(p,'TOPDECK',x,'DISCARD','DECK_BOTTOM',e)
    elif e=='Deliver': s.deliver=True
    elif e=='Mirror': s.mirror+=1
    elif e=='Rush': s.rush+=1
    elif e=='Foray':
      l=sorted(set(H),key=lambda x:(not s.green(x) and x!='Curse',s.worth(x)))[:3]
      for x in l: s.disc(p,x,e)
      if len(l)==3: s.loot(p,e)
    elif e=='Invasion':
      l=[x for x in H if ATT(x)]
      if l: x=max(sorted(l),key=base); H.remove(x); s.stats['Invasion attack']+=1; s.put(p,x,'HAND',e)
      s.gain(p,'Duchy',e); o=s.opts(A); o=s.safe(p,o) or o
      if o: s.gain(p,max(o,key=lambda c:(s.worth(c),c)),e,'DECK_TOP')
      c=s.loot(p,e)
      if c and c in s.X[p]: s.X[p].remove(c); s.put(p,c,'DISCARD',e)
    elif e=='Journey': s.jour=True
    elif e=='Launch':
      s.buying=False; s.draw(p,1,e); s.ac+=1; s.bu+=1; s.phases(p)
    elif e=='Looting': s.loot(p,e)
    elif e=='Maelstrom':
      for x in (junk()+sorted([x for x in H if not s.junk(p,x)],key=s.worth))[:3]: s.tr(p,x,e)
      for o in s.others():
        if len(s.H[o])>=5: s.tr(o,s.least(s.H[o]),e); s.stats['Maelstrom hits']+=1
    elif e=='Peril': x=min([x for x in H if A(x)],key=lambda x:(base(x),x)); s.tr(p,x,e); s.loot(p,e)
    elif e=='Prepare':
      for x in H[:]: s.aside(p,x,e)
    elif e=='Prosper':
      s.loot(p,e)
      for x in sorted(s.opts(lambda z:s.T(z) and z not in('Copper','Curse')),key=lambda z:-base(z))[:4]:
        if s.sup[x]>0 and s.safe(p,[x]): s.gain(p,x,e)
    elif e=='Scrounge':
      j=junk()
      if j and not('Estate' in s.trash and s.r.random()<.6): s.tr(p,j[0],e)
      elif 'Estate' in s.trash:
        s.gain(p,'Estate',e,None,'GAIN','TRASH'); y=s.pickgain(p,s.upto(5)); s.stats['Scrounge gain']+=1
        if y: s.gain(p,y,e)
  def phases(s,p):
    n=0
    while s.ac>0 and (c:=s.act(p)): s.play(p,c); n+=1; assert n<400
    s.buying=True; s.treasures(p); s.best=max(getattr(s,'best',(0,)),(s.co,s.t,p)); s.pay(p)
  def pay(s,p): n=min(s.co,s.debt[p]); s.debt[p]-=n; s.co-=n
  def leave(s,o,l,back):
    "Cards discarded from play."
    for i in l:
      if s.is_(i.c,'Reckless'): s.sup[i.c]+=1; s.ev(o,'RETURN',i.c,'IN_PLAY',None,'Reckless'); s.stats['Reckless returned']+=1
      elif s.is_(i.c,'Tireless'): back.append((o,s.aside(o,i.c,'Tireless','IN_PLAY')))
      else: s.X[o].append(i.c)
  def turn(s,p,x=0):
    s.reset(p); s.x=x; s.avoid=0; H=s.H[p]; s.turns[p]+=not x
    if H: s.calls.append(['log_starting_hand',dict(player_identifier=p,turn_number=s.t,hand=dict(Counter(H)),**s.ctx())])
    if s.t==1 and not x and p in s.inh: s.ev(p,'GAIN',s.tt['Inherited'],'SUPPLY',None,'Inherited'); s.ev(p,'RETURN',s.inh[p],None,None,'Inherited')
    s.start(p); s.phases(p)
    while s.bu>0 and not s.debt[p]:
      f=s.finisher(p)
      if f: c=f[0]; s.closer='on purpose'
      else:
        c=s.want(p,s.buyable(p)); e=s.pickevent(p,c)
        if e: s.event(p,e); s.pay(p); continue
      if not c: break
      s.bu-=1; s.co-=s.cost(c); s.gain(p,c,None,None,'BUY'); s.pay(p)
    if not s.greened:
      for i in [i for i in s.P[p] if i.c=='Treasury']: s.P[p].remove(i); s.D[p].append('Treasury'); s.ev(p,'TOPDECK','Treasury','IN_PLAY','DECK_TOP','Treasury')
    s.buying=False
    f=s.tt.get('Friendly')
    if f in H and s.sup[f]>0 and s.own(p)[f]<6 and s.safe(p,[f]): s.tick('Friendly'); s.disc(p,f,'Friendly'); s.gain(p,f,'Friendly')
    f=s.tt.get('Patient')
    while f in H: s.tick('Patient'); s.aside(p,f,'Patient')
    if s.five:
      for i in s.tasks: s.later(p,i,'task')
    for c,n in Counter(H).items(): s.ev(p,'CLEANUP',c,'HAND',None,None,n)
    back=[]
    if not s.jour:
      for _ in range(s.trick):
        l=[i for i in s.P[p] if s.T(i.c) and not i.stays(s.P[p])]
        if l: i=max(l,key=lambda i:(COIN[i.c],i.c)); s.P[p].remove(i); s.endhand.append((p,s.aside(p,i.c,'Trickster','IN_PLAY')))
    stay=[i for i in s.P[p] if s.jour or i.stays(s.P[p])]
    for c,n in Counter(i.c for i in stay).items(): s.ev(p,'STAY_IN_PLAY',c,None,None,None,n)
    s.X[p]+=H[:]; H.clear(); s.leave(p,[i for i in s.P[p] if i not in stay],back); s.P[p]=stay; s.lastg[p]=s.mygains
    for o in s.others(): l=[i for i in s.P[o] if i.off and not i.stays(s.P[o])]; s.P[o]=[i for i in s.P[o] if i not in l]; s.leave(o,l,back)
    extra=s.outp or s.jour; s.stats['Journey turn']+=s.jour; s.br=s.qr=0; H+=[c for c in (s.pop(p) for _ in range(3 if s.outp else 5)) if c]
    for o,b in s.endhand: s.fetch(o,b)
    for o,b in back: s.B[o]=[y for y in s.B[o] if y is not b]; s.D[o].append(b[1]); s.tick('Tireless'); s.ev(o,'TOPDECK',b[1],'SET_ASIDE','DECK_TOP','Tireless')
    s.endhand=[]; s.flush(); own=sum(sum(s.own(q).values()) for q in s.N); assert sum(s.sup.values())+len(s.trash)+own==s.total and min(s.sup.values())>=0
    if s.SNAP:
      C=lambda l:dict(Counter(l)); s.snaps.append(dict(t=s.t,p=p,x=s.x,H={q:C(s.H[q]) for q in s.N},D={q:C(s.D[q]) for q in s.N},X={q:C(s.X[q]) for q in s.N},P={q:C(s.inplay(q)) for q in s.N},A={q:C(s.M[q]+s.NV[q]+[b[1] for b in s.B[q]]) for q in s.N},trash=C(s.trash),sup=dict(s.sup),tok={q:s.tok[q] for q in s.N},sun=0))
    return extra
def play(a,snap=False):
  no,g,seed=a; s=Plun(no,g,seed); s.SNAP=snap; s=s.run()
  if not s: return None
  tr=', '.join(f'{t} on {c}' for t,c in g['traits'].items()); note=f"SIMULATED game: played out by a script (plun.py game {no+1}, seed {seed}); not observed real play."+(f' Traits: {tr}.' if tr else '')
  return dict(start=dict(player_names=s.N,uses_platinum_colony=True,expansion_set='Plunder + '+' + '.join(sorted({CARDS[c]['set'] for c in g['kingdom']}-{'Plunder'})),notes=note),setup=dict(kingdom_cards=g['kingdom']+list(g['traits'])+g['events']),g=g,calls=s.calls,finish=dict(winner_identifier=s.win,final_scores=s.vp,placements=s.pl,final_decks=s.decks),turns=dict(s.turns),seed=seed,hist=s.hist,stats={k:v for k,v in s.stats.items() if v},why=s.why,empty=s.empt,last=s.last,t=s.t,when=None,evs=s.evs,snaps=s.snaps)
def deal(seed,n=48):
  "48 Kingdoms: six Plunder cards or so each, the rest from the older sets, plus two of the 30 Events and Traits."
  r=random.Random(seed); pool=lambda cs,m:[c for _ in range(m//len(cs)+1) for c in r.sample(cs,len(cs))][:m]; oth=[c for c in ALL if c not in PL]
  while True:
    a,b,l=pool(PL,n*6),pool(oth,n*4),pool(EVENTS+TRAITS,n*2); out=[]
    for j in range(n):
      for _ in range(3000):
        k=a[j*6:j*6+6]+b[j*4:j*4+4]; L=l[2*j:2*j+2]; loose=[c for c in k if c not in('Throne Room',KC,'Tiara',"King's Cache")]
        ok=len(set(k))==10 and len(set(L))==2 and not({'Throne Room',KC}&set(k) and players.conflicts(k)) and any(WHERE[c]=='village' for c in k) and sum(WHERE[c]=='attack' for c in k)<=4
        if ok: break
        i=r.randrange(n); x=r.randrange(6) if r.random()<.5 else None
        if x is not None: u,v=j*6+x,i*6+r.randrange(6); a[u],a[v]=a[v],a[u]
        else: u,v=j*4+r.randrange(4),i*4+r.randrange(4); b[u],b[v]=b[v],b[u]
        if r.random()<.2: u,v=2*j+r.randrange(2),2*i+r.randrange(2); l[u],l[v]=l[v],l[u]
    for j in range(n):
      k=a[j*6:j*6+6]+b[j*4:j*4+4]; L=l[2*j:2*j+2]
      if len(set(k))<10 or len(set(L))<2 or ({'Throne Room',KC}&set(k) and players.conflicts(k)): break
      tr={}; piles=[c for c in k if (A(c) or CARDS[c]['t']) and not V(c)]; r.shuffle(piles)
      for t in L:
        if t in TRAITS: c=next((c for c in piles if (t!='Patient' or A(c)) and (t not in('Friendly','Inherited') or c!='Siren') and not(t=='Tireless' and c in DUR) and not(t=='Reckless' and c in('Throne Room',KC,'Tiara',"King's Cache",'Rice','Aristocrat'))),piles[0]); piles.remove(c); tr[t]=c
      out.append(dict(kingdom=k,events=sorted(e for e in L if e in EVENTS),traits=tr))
    if len(out)==n and len({frozenset(g['kingdom']) for g in out})==n: return out
Plun.lookev=True
