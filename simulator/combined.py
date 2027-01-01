"""Plunder and Rising Sun together."""
import json,random,sys; from collections import Counter; from concurrent.futures import ProcessPoolExecutor
import engine,players,rising_sun,plunder; from players import *; from plunder import PL,EVENTS as PEV,TRAITS,Plun; from rising_sun import Mix,Sun,OMENS,SHADOW,DEBT,PROPH,RSK,MINE,EVENTS as SEV
CARDS=engine.CARDS; NAMES=engine.NAMES; W={**players.WHERE,**rising_sun.W}; rising_sun.W.update(W); COMMAND={'Daimyo','Flagship'}; PERMISSIVE=[c for c in OLD]
plunder.ENDDRAW.add('Foresight'); rising_sun.PRACT+=['Trickster','Maroon','Longship','Harbor Village','Stowaway','Pilgrim','Mapmaker','Fortune Hunter','Swamp Shacks','Grotto','Mining Road','Shaman','Frigate','Tools']
class Combo(Plun,Mix):
  NOG=DEBT
  def __init__(s,no,g,seed):
    s.tt=g['traits']; s.pile={c:t for t,c in s.tt.items()}; s.avoid=0; s.a=None; s.inh={}; s.deliver=False; s.mirror=s.rush=0; s.done_ev=set(); s.old=set()
    Mix.__init__(s,no,g,seed); CARDS['Spell Scroll']['a']=True
    if 'Inherited' in s.tt:
      c=s.tt['Inherited']
      for p in s.N:
        l=s.D[p]+s.H[p]; x='Copper' if s.r.random()<.5 else 'Estate'; l.remove(x); l.append(c); s.sup[c]-=1; s.inh[p]=x
        if x=='Copper': s.sup[x]+=1
        else: s.total-=1
        s.r.shuffle(l); s.H[p]=l[:5]; s.D[p]=l[5:]
      s.stats['trait Inherited']+=5
  def reset(s,p): super().reset(p)
  def pop(s,p):
    if not s.D[p]:
      l,s.X[p]=s.X[p],[]
      if p==s.a and s.avoid:
        j=sorted([x for x in l if s.green(x) or x in('Curse','Copper')],key=s.worth)[:3*s.avoid]; s.avoid=0
        for x in j: l.remove(x)
        s.X[p]=j; s.stats['Avoid kept cards out']+=bool(j)
      s.r.shuffle(l); l=[c for c in l if c in SHADOW]+[c for c in l if c not in SHADOW]; f=s.tt.get('Fated')
      if f in l: l=[x for x in l if x!=f]+[x for x in l if x==f]; s.tick('Fated')
      s.D[p]=l
    return s.D[p].pop() if s.D[p] else None
  def token(s,p):
    was=s.on; old=list(s.K); super().token(p)
    if s.on and not was and s.pro=='Divine Wind': s.K=s.K+[c for c in old if c in('Shaman','Pirate','Stowaway')]
  # --- gaining: Traits and Deliver first, then the Prophecy
  def seen(s,p,c,to,lab,tower):
    if not lab and not tower:
      if s.act_on('Rapid Expansion') and (A(c) or s.T(c)): lab='Rapid Expansion'; s.stats['effect']+=1
      elif s.act_on('Progress'): s.stats['effect']+=to!='DECK_TOP'; to='DECK_TOP'
    return ('SET_ASIDE' if lab else to),lab
  def upkeep(s,p,c,pile):
    s.bg+=p==s.a and s.buying
    if c=='Gold': s.gold.add(p)
    if p==s.a and s.act_on('Harsh Winter'):
      s.stats['effect']+=1
      if s.pd[pile]: s.debt[p]+=s.pd[pile]; s.pd[pile]=0
      else: s.pd[pile]=2
  def follow(s,p,c,k):
    if s.act_on('Bureaucracy') and (k>0 or c in DEBT) and s.sup['Copper']: s.stats['effect']+=1; s.stats['Bureaucracy on Loot']+=c in LOOT; s.gain(p,'Copper','Bureaucracy')
    if s.act_on('Growth') and s.T(c):
      o=s.opts(lambda x:s.cost(x)<k and x!='Curse') or s.opts(lambda x:s.cost(x)<k)
      if o: s.stats['effect']+=1; s.stats['Growth on Loot']+=c in LOOT; s.gain(p,s.pickgain(p,o),'Growth')
  def gain(s,p,c,why,to=None,act='GAIN',frm='SUPPLY'):
    if frm=='SUPPLY' and s.sup[c]<=0: return False
    k=s.cost(c); tower=to is None and c in('Curse','Copper') and 'Watchtower' in s.H[p]; lab=None
    if to!='SET_ASIDE':
      if s.is_(c,'Hasty'): lab='Hasty'; s.tick('Hasty')
      elif s.deliver and p==s.a: lab='Deliver'
    to,lab=s.seen(p,c,to,lab,tower)
    if lab: s.want_lab=(p,c,lab)
    s.upkeep(p,c,c); assert Smart.gain(s,p,c,why,to,act,frm); s.follow(p,c,k); return True
  def loot(s,p,why,to=None):
    if not s.lootpile: return
    c=s.lootpile.pop(); s.total+=1; k=s.cost(c); to,lab=s.seen(p,c,to,'Deliver' if s.deliver and p==s.a else None,False)
    if lab:
      b=[lab,c]; s.B[p].append(b); s.stats[lab+' on Loot']+=1
      if lab=='Deliver': s.endhand.append((p,b)); s.stats['Delivered']+=1
    else: {'HAND':s.H,'DECK_TOP':s.D,None:s.X}[to][p].append(c); s.stats['Progress on Loot']+=s.act_on('Progress')
    s.upkeep(p,c,'Loot'); s.ev(p,'GAIN',c,'NON_SUPPLY',to,why); s.stats['Loot gained']+=1; s.after(p,c); s.follow(p,c,k); return c
  # --- playing
  def core(s,p,i):
    c=i.c
    if c in OMENS: s.token(p)
    if p!=s.a: return s.new(p,i) if c in NEW else engine.Game.do(s,p,i)
    if s.T(c):
      if s.act_on('Enlightenment') and not s.buying: s.np+=1; s.draw(p,1,c); s.ac+=1; s.stats['effect']+=1; s.stats['Treasure as Action']+=1; s.stats['Loot as Action']+=c in LOOT; s.stats['Treasure Duration as Action']+=c in DUR; s.corsair(p,i); return
      if s.act_on('Good Harvest') and c not in s.gh: s.bu+=1; s.co+=1; s.stats['effect']+=1
      s.gh.add(c)
      if s.act_on('Panic'): s.bu+=2
      if c=='Rice': s.bu+=1; s.co+=len(set().union(*map(rising_sun.TY,s.inplay(p))))
      elif c in NEW: s.new(p,i)
      else: s.treasure(p,i)
    elif c in MINE: s.np+=1; s.mine(p,i)
    elif c in NEW: s.new(p,i)
    else: engine.Game.do(s,p,i)
  def do(s,p,i):
    c=i.c; act=A(c); mine=act and p==s.a; hv,b=0,s.co; fl=[]; reps=[]
    if mine:
      hv,s.hv=s.hv,0
      if c not in COMMAND: fl=s.fire(p,'Flagship'); reps,s.dq=s.dq,[]
    for n in range(1+s.is_(c,'Reckless')):
      if n: s.tick('Reckless'); s.np-=mine; s.stats['Reckless Omen']+=c in OMENS
      s.odd=c
      try: s.core(p,i)
      finally: s.odd=None
    if mine and hv and s.co>b: s.co+=hv; s.stats['Harbor Village coin']+=hv
    if mine and s.act_on('Great Leader'): s.ac+=1; s.stats['effect']+=1
    if ATT(c) and p==s.a and s.act_on('Approaching Army'): s.co+=1; s.stats['effect']+=1
    for w in fl: w[1].kids.append(i); s.stats['Flagship repeats']+=1; s.hist.append((s.t,p,'Flagship',c,2)); s.again(p,i,'Flagship')
    for w in reps: w.kids.append(i); s.hist.append((s.t,p,'Daimyo',c,2)); s.stats['Daimyo replays']+=1; s.again(p,i,'Daimyo')
    if act and any(p in h for _,h in s.frig):
      while len(s.H[p])>4: s.disc(p,s.least(s.H[p],True),'Frigate'); s.stats['Frigate discard']+=1; s.stats['Frigate discard off turn']+=p!=s.a
    if s.is_(c,'Inspiring') and p==s.a:
      l=[x for x in s.H[p] if A(x) and x not in s.inplay(p) and s.useful(p,x)]
      if l: x=max(sorted(l),key=base); s.H[p].remove(x); s.tick('Inspiring'); s.put(p,x,'HAND','Inspiring')
  def act(s,p):
    H=s.H[p]; l=[x for x in H if A(x) and not s.T(x)]
    if 'Siren' in s.K and len(l)==1 and base(l[0])<=4 and l[0]!='Siren' and 3<=s.est(p)<=5 and s.own(p)['Siren']<dict(s.plan[p]).get('Siren',0): return None
    if s.act_on('Enlightenment') and (s.D[p] or s.X[p]) and s.stats['effect']<400:
      x=next((x for x in sorted(H) if s.T(x) and x in NEW and COIN[x]<=(3 if x in LOOT else 1)),None)
      if x and s.r.random()<.5: return x
    return Mix.act(s,p)
  # --- turn
  def pickevent(s,p,w):
    l=[Plun.pickevent,Mix.pickevent]; s.r.shuffle(l); return l[0](s,p,w) or l[1](s,p,w)
  def event(s,p,e): (Mix if e in SEV else Plun).event(s,p,e); s.done_ev.add(e)
  phases=Sun.phases
  def leave(s,o,l,back):
    for i in l:
      c=i.c
      if s.is_(c,'Reckless') and c in s.sup: s.sup[c]+=1; s.ev(o,'RETURN',c,'IN_PLAY',None,'Reckless'); s.stats['Reckless returned']+=1
      elif s.is_(c,'Tireless'): back.append((o,s.aside(o,c,'Tireless','IN_PLAY')))
      elif s.act_on('Panic') and s.T(c):
        if c in LOOT: s.lootpile.insert(0,c); s.total-=1; s.stats['Panic on Loot']+=1
        else: s.sup[c]+=1
        s.ev(o,'RETURN',c,'IN_PLAY',None,'Panic'); s.stats['effect']+=1
      else: s.stats['Reckless pile gone']+=s.is_(c,'Reckless'); s.X[o].append(c)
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
        if c not in('Colony','Province','Platinum'): c=s.debtbuy(p) or c
        if s.shr and not s.bg and c and c not in DEBT and s.cost(c)<=4: break
      if not c: break
      s.bu-=1; s.co-=s.cost(c); s.debt[p]+=DEBT.get(c,0); assert s.co>=0; s.gain(p,c,None,None,'BUY'); s.pay(p)
    if not s.greened:
      for i in [i for i in s.P[p] if i.c=='Treasury']: s.P[p].remove(i); s.D[p].append('Treasury'); s.ev(p,'TOPDECK','Treasury','IN_PLAY','DECK_TOP','Treasury')
    s.buying=False
    if not s.bg:
      for _ in range(s.shr):
        o=s.opts(lambda z:s.cost(z)<=4 and z!='Curse'); c=s.pickgain(p,s.safe(p,o) or o)
        if c: s.gain(p,c,'River Shrine'); s.stats['River Shrine gain']+=1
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
    stay=[i for i in s.P[p] if s.jour or i.stays(s.P[p])]
    for c,n in Counter(i.c for i in stay).items(): s.ev(p,'STAY_IN_PLAY',c,None,None,None,n)
    s.X[p]+=H[:]; H.clear(); s.leave(p,[i for i in s.P[p] if i not in stay],back); s.P[p]=stay; s.lastg[p]=s.mygains
    for o in s.others(): l=[i for i in s.P[o] if (i.off or i.kids) and not i.stays(s.P[o])]; s.stats['Repeater left off turn']+=sum(bool(i.kids) for i in l); s.P[o]=[i for i in s.P[o] if i not in l]; s.leave(o,l,back)
    extra=s.outp or s.jour; s.stats['Journey turn']+=s.jour; s.br=s.qr=0; H+=[c for c in (s.pop(p) for _ in range(3 if s.outp else 5)) if c]
    for o,b in s.endhand: s.fetch(o,b)
    for o,b in back: s.B[o]=[y for y in s.B[o] if y is not b]; s.D[o].append(b[1]); s.tick('Tireless'); s.ev(o,'TOPDECK',b[1],'SET_ASIDE','DECK_TOP','Tireless')
    s.endhand=[]; s.flush(); own=sum(sum(s.own(q).values()) for q in s.N); assert sum(s.sup.values())+len(s.trash)+own==s.total,'cards do not add up'; assert min(s.sup.values())>=0,'negative pile'
    if s.SNAP:
      C=lambda l:dict(Counter(l)); s.snaps.append(dict(t=s.t,p=p,x=s.x,H={q:C(s.H[q]) for q in s.N},D={q:C(s.D[q]) for q in s.N},X={q:C(s.X[q]) for q in s.N},P={q:C(s.inplay(q)) for q in s.N},A={q:C(s.M[q]+s.NV[q]+[b[1] for b in s.B[q]]) for q in s.N},trash=C(s.trash),sup=dict(s.sup),tok={q:s.tok[q] for q in s.N},sun=s.sun))
    return extra
def off():
  for c in rising_sun.TRE: CARDS[c]['a']=False
  CARDS['Spell Scroll']['a']=True
def play(a,snap=False):
  no,g,seed=a; off(); s=Combo(no,g,seed); s.SNAP=snap
  try: s=s.run()
  finally: off()
  if not s: return None
  return dict(start=dict(player_names=s.N,uses_platinum_colony=True,expansion_set='Plunder + Rising Sun mix',notes=f'SIMULATED game: combo.py game {no+1}, seed {seed}; not observed real play.'),setup=dict(kingdom_cards=g['kingdom']+list(g['traits'])+g['events']+[s.pro],**({'riverboat_card':g['boat']} if g.get('boat') else {})),g=g,calls=s.calls,finish=dict(winner_identifier=s.win,final_scores=s.vp,placements=s.pl,final_decks=s.decks),turns=dict(s.turns),seed=seed,hist=s.hist,stats={k:v for k,v in s.stats.items() if v},why=s.why,empty=s.empt,last=s.last,t=s.t,when=s.when,sun=s.sun,evs=s.evs,snaps=s.snaps)
PBOAT=['Trickster','Pilgrim','First Mate','Wealthy Village','Mining Road']
def deal(seed,n=60):
  "60 Kingdoms: every Prophecy four times, 2 Omens, 5 Plunder, 1 other Rising Sun and 2 older cards, and two Events or Traits."
  r=random.Random(seed); pool=lambda cs,m:[c for _ in range(m//len(cs)+1) for c in r.sample(cs,len(cs))][:m]; bad=lambda k:bool({'Throne Room',KC}&set(k) and players.conflicts(k)) or len(set(k)&{'Shaman','Lurker'})>1 or len(set(k)&{'Tiara',"King's Cache"})>1
  boats=[c for c in PBOAT if base(c)==5 and A(c) and c not in DUR]+['Laboratory','Witch','Festival','Market','Council Room']; om=sorted(OMENS); rs=[c for c in RSK if c not in OMENS]; P=PROPH*(n//15); allk=sorted(set(OLD+PL+RSK)); out=[]
  a,b,c_,o=pool(om,n*2),pool(PL,n*5),pool(rs,n),pool(OLD,n*2); L=pool(PEV+TRAITS,n*2*3//4)+pool(SEV,n*2//4); r.shuffle(L)
  G=[[a[2*j:2*j+2],b[5*j:5*j+5],c_[j:j+1],o[2*j:2*j+2],L[2*j:2*j+2]] for j in range(n)]
  def hard(j): k=sum(G[j][:4],[]); return 5*(10-len(set(k)))+5*(2-len(set(G[j][4])))+4*bad(k)+2*(not any(W[c]=='village' for c in k))+(sum(W[c]=='attack' for c in k)>4)
  for _ in range(400000):
    l=[j for j in range(n) if hard(j)] if _%50==0 else l
    if not l: break
    j=r.choice(l); i=r.randrange(n); q=r.randrange(5); x,y=r.randrange(len(G[j][q])),r.randrange(len(G[i][q]))
    if i==j: continue
    t=hard(i)+hard(j); G[i][q][y],G[j][q][x]=G[j][q][x],G[i][q][y]
    if hard(i)+hard(j)>t: G[i][q][y],G[j][q][x]=G[j][q][x],G[i][q][y]
  assert not sum(map(hard,range(n))),[hard(j) for j in range(n)]
  nb=0; reck=0
  for j in range(n):
    k=sum(G[j][:4],[]); g=dict(kingdom=k,prophecy=P[j],events=sorted(e for e in G[j][4] if e not in TRAITS),traits={})
    piles=[c for c in k if (A(c) or CARDS[c]['t']) and not V(c)]; r.shuffle(piles)
    for t in G[j][4]:
      if t not in TRAITS: continue
      if t=='Reckless':
        reck+=1
        if reck%2: piles.sort(key=lambda c:c not in OMENS)   # half of the time on an Omen
      c=next(c for c in piles if (t!='Patient' or A(c)) and (t not in('Friendly','Inherited') or c!='Siren') and not(t=='Tireless' and c in DUR) and not(t=='Reckless' and c in('Throne Room',KC,'Tiara',"King's Cache",'Rice','Aristocrat','Daimyo','Flagship','Riverboat'))); piles.remove(c); g['traits'][t]=c
    if P[j]=='Approaching Army': g['added']=r.choice([c for c in allk if ATT(c) and c not in k and not bad(k+[c])]); g['kingdom']=k+[g['added']]
    if 'Riverboat' in k: g['boat']=[c for c in boats if c not in g['kingdom']][nb%4]; nb+=1
    if P[j]=='Divine Wind':
      while True:
        w=r.sample([c for c in PL if c not in k],5)+r.sample([c for c in allk if c not in PL and c not in k and c not in('Riverboat',g.get('boat'))],5)
        if any(W[c]=='village' for c in w) and not bad(k+w) and g.get('boat') not in w: break
      g['wind']=w
    out.append(g)
  return out
