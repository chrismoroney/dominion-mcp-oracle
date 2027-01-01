"""Players who weigh their buys, and the Plunder Kingdom cards and Loot."""
import json,random,sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import engine; from engine import *
C2=json.load(open(S+'/cards_plunder.json')); engine.CARDS.update({n:dict(d) for n,d in C2.items() if n not in engine.CARDS}); CARDS=engine.CARDS
LOOT=[n for n,d in C2.items() if d['kind']=='Loot']; BASIC={'Copper','Silver','Gold','Platinum','Estate','Duchy','Province','Colony','Curse'}
engine.COIN.update({n:0 for n,d in C2.items() if d['t'] and n not in engine.COIN}); engine.COIN.update({'Jewelled Egg':1,'Pickaxe':1,'Rope':1,'Sack of Loot':1,'Endless Chalice':1,'Doubloons':3,'Figurehead':3,'Hammer':3,'Insignia':3,'Jewels':3,'Prize Goat':3,'Puzzle Box':3,'Sextant':3,'Shield':3,'Staff':3,'Sword':3}); COIN=engine.COIN
NEWDUR={'Grotto','Search','Secluded Shrine','Siren','Stowaway','Taskmaster','Cabin Boy','Flagship','Landing Party','Crew','Cutthroat','Enlarge','Frigate','Longship','Quartermaster','Samurai','Cage','Abundance','Gondola','Rope','Buried Treasure','Amphora','Endless Chalice','Figurehead','Jewels'}; engine.DUR|=NEWDUR; DUR=engine.DUR
SCRIPT='fif.py'
RS=['Rice','Samurai','Snake Witch','Rice Broker','Aristocrat','Craftsman']
OLD=[n for n,d in CARDS.items() if d['set'] in('Base 2E','Intrigue 2E','Prosperity 2E','Seaside 2E') and n not in BASIC]; PL=[n for n,d in C2.items() if d['set']=='Plunder' and d['kind']=='Kingdom Card']; ALL=OLD+PL+RS; assert len(ALL)==150
NEW=set(PL)|set(RS)|set(LOOT)|{'Market','Bazaar','Pawn','Moneylender'}
engine.GIVE.update({'Market':(1,1,1,1),'Bazaar':(2,1,0,1),'Grotto':(1,0,0,0),'Search':(0,2,0,0),'Shaman':(1,1,0,0),'Secluded Shrine':(0,1,0,0),'Taskmaster':(1,1,0,0),'Cabin Boy':(1,0,0,1),'Flagship':(0,2,0,0),'Fortune Hunter':(0,2,0,0),'Harbor Village':(2,0,0,1),'Landing Party':(2,0,0,2),'Swamp Shacks':(2,0,0,0),'Crew':(0,0,0,3),'Frigate':(0,3,0,0),'Longship':(2,0,0,0),'Mining Road':(1,2,1,0),'Pilgrim':(0,0,0,4),'Wealthy Village':(2,0,0,1),'Snake Witch':(1,0,0,1),'Rice Broker':(1,0,0,0)}); GIVE=engine.GIVE
engine.FIRST[:0]=['Bazaar','Wealthy Village','Harbor Village','Landing Party','Longship','Swamp Shacks']; engine.FIRST+=['Market','Cabin Boy','Taskmaster','Mining Road','Shaman','Snake Witch','Aristocrat','Rice Broker','Grotto']
engine.LAST[:0]=['Flagship','Trickster','Siren','Samurai','Crew','Pilgrim','First Mate','Cutthroat','Frigate']; i=engine.LAST.index('Mint'); engine.LAST[i:i]=['Quartermaster','Enlarge','Stowaway','Mapmaker','Maroon','Fortune Hunter','Moneylender','Pawn','Search','Secluded Shrine','Craftsman']
FIRST,LAST=engine.FIRST,engine.LAST; I.perm=False; I.off=False; I.stays=lambda s,play:s.on or s.perm or any(k in play and k.stays(play) for k in s.kids)
ROLE=dict(
 village=['Village',WV,'Fishing Village','City','Mining Village','Native Village','Festival','Bazaar','Shanty Town','Harbor Village','Landing Party','Longship','Swamp Shacks','Wealthy Village','Throne Room',KC,'Aristocrat','Nobles','Diplomat'],
 cantrip=['Laboratory','Caravan','Grand Market','Market','Treasury','Peddler','Sentry','Merchant','Harbinger','Sea Chart','Wishing Well','Secret Passage','Haven','Poacher','Mill','Warehouse','Cellar','Lighthouse','Sailor','Tide Pools','Cabin Boy','Taskmaster','Grotto','Mining Road','Rice Broker','Conspirator','Pawn'],
 draw=['Smithy','Moat','Council Room','Wharf','Courtyard','Library','Patrol','Magnate','Watchtower','Vault','Crew','Pilgrim','First Mate','Mapmaker','Stowaway','Maroon','Tactician','Vassal'],
 attack=['Witch','Sea Witch','Charlatan','Torturer','Militia','Bandit','Bureaucrat','Rabble','Clerk','Blockade','Corsair','Cutpurse','Minion','Replace','Swindler','Cutthroat','Frigate','Siren','Trickster','Samurai','Snake Witch'],
 trash=['Chapel','Steward','Masquerade','Bishop','Remodel','Expand','Forge','Trading Post','Moneylender','Upgrade','Lookout','Shaman','Enlarge','Salvager','Mine','Secluded Shrine','Crucible','Investment','Lurker'],
 gainer=['Workshop','Ironworks','Artisan','Tools','Smugglers','Quartermaster','Craftsman','Treasure Map','Search','Anvil','Silver Mine'],
 pay=['Monument','Bridge','Merchant Ship','Baron','Courtier','Monkey','Outpost','Pirate','Flagship','Fortune Hunter','Mint'],
 money=['Bank','Hoard','Collection','Crystal Ball','Quarry','Tiara','War Chest','Astrolabe','Harem','Cage','Jewelled Egg','Abundance','Gondola','Rope','Buried Treasure','Figurine','Pendant','Pickaxe','Sack of Loot',"King's Cache",'Rice'],
 vp=['Gardens','Duke','Island'])
WHERE={c:r for r,l in ROLE.items() for c in l}; assert set(WHERE)==set(ALL),(set(ALL)-set(WHERE),set(WHERE)-set(ALL))
# Strategy: which roles it buys (role, copies in all), and how far along the game must be before it buys (Colony, Province).
STRAT={'Big Money':([('money',4),('draw',2),('attack',1)],(0,.15)),'Engine':([('trash',1),('village',4),('draw',4),('cantrip',4),('pay',1)],(.2,.45)),'Attacker':([('attack',4),('village',2),('cantrip',2),('draw',1)],(.1,.3)),
 'Slow Builder':([('trash',2),('cantrip',5),('money',2),('gainer',1)],(.2,.55)),'Rush':([('vp',7),('gainer',3),('pay',2),('cantrip',2)],(0,.25))}
def conflicts(k):
  k=set(k); multi=k&{'Throne Room',KC}; tre=k&{'Tiara',"King's Cache"}
  perm={'Search','Cutthroat','Quartermaster','Samurai','Flagship','Landing Party','Secluded Shrine','Cabin Boy','Crew','Snake Witch','Taskmaster','Siren','Treasure Map','Craftsman','Enlarge'}
  loot={'Search','Cutthroat','Jewelled Egg','Pickaxe','Sack of Loot','Wealthy Village'}
  return bool(multi&{KC} and 'Throne Room' in k) or len(tre)>1 or bool(multi and k&(perm|loot)) or bool(tre and k&(loot|{'Cage','Abundance','Gondola','Buried Treasure','Rope','Crucible','Tools','Silver Mine','Figurine','Investment'})) or len(k&{'Shaman','Lurker'})>1 or len(k&{'Tools','Snake Witch'})>1
ASIDE={'Haven','Island','Native Village','Blockade','Grotto','Cage','Quartermaster','Trickster'}
def kingdoms(seed):
  r=random.Random(seed); past=[set(k) for k,_ in engine.GAMES]
  while True:
    l=ALL[:]; r.shuffle(l); g=[l[j::15] for j in range(15)]
    for _ in range(6000):
      cost=lambda k,j:9*conflicts(k)+3*(sum(WHERE[c]=='village' for c in k)==0)+3*(len({CARDS[c]['set'] for c in k})<4)+3*any(len(set(k)&p)>3 for p in past)+2*(len(set(k)&ASIDE)>1)+2*(sum(WHERE[c] in('trash',) for c in k)==0)
      t=[cost(k,j) for j,k in enumerate(g)]
      if not sum(t): return g
      a=r.choice([j for j in range(15) if t[j]]); b=r.randrange(15); x,y=r.randrange(10),r.randrange(10)
      if a==b: continue
      g[a][x],g[b][y]=g[b][y],g[a][x]
      if cost(g[a],a)+cost(g[b],b)>t[a]+t[b]: g[a][x],g[b][y]=g[b][y],g[a][x]
def plans(K,r):
  "A random strategy for each player, and which Kingdom cards it wants."
  have={ro:[c for c in K if WHERE[c]==ro] for ro in ROLE}; out={}; pool=[n for n in STRAT if n!='Rush' or have['vp'] or have['gainer']]; pick=pool[:]; r.shuffle(pick); pick=(pick+[r.choice(pool) for _ in range(5)])[:5]
  for p,n in zip(NAMES,pick):
    pl=[]
    for ro,q in STRAT[n][0]:
      cs=have[ro][:]; r.shuffle(cs); cs=cs[:2 if ro!='trash' else 1]
      for j,c in enumerate(cs): pl.append((c,max(1,q-q//2 if j==0 and len(cs)>1 else q//2 if j else min(q,4 if ro!='vp' else 7))))
    if n=='Rush' and 'Duke' in K: pl=[('Duchy',6)]+pl
    out[p]=[n,pl]
  for c in K:
    if not any(c==x for _,pl in out.values() for x,_ in pl): out[r.choice(NAMES)][1].append((c,1 if WHERE[c] in('trash','attack') else 2))
  return out
class Smart(engine.Game):
  def __init__(s,no,K,seed):
    r=random.Random(seed*7+1); P=plans(K,r); s.strat={p:v[0] for p,v in P.items()}; engine.GAMES[:]=[(K,{p:v[1] for p,v in P.items()})]; s.watch={p:[] for p in NAMES}; s.frig=[]; s.debt=Counter(); s.lootpile=LOOT*2; s.held=[]; s.passed=[]; s.closer=None; s.pressed=0; super().__init__(0,seed); s.no=no; s.r.shuffle(s.lootpile)
  def reset(s,p): super().reset(p); s.hv=s.road=s.trick=0; s.five=s.insig=False; s.first=None; s.tasks=[]; s.endhand=[]
  def later(s,p,i,f,*z): s.next[p].append((i.c,'my',(f,i,*z))); i.on=True
  def watcher(s,p,i,data=None): i.perm=True; s.watch[p].append([i.c,i,data])
  def fire(s,p,name):
    l=[w for w in s.watch[p] if w[0]==name]; s.watch[p]=[w for w in s.watch[p] if w[0]!=name]
    for w in l: w[1].perm=False; w[1].off=p!=s.a
    return l
  # --- score and endings
  def score(s,p,add=()):
    d=s.own(p); d.update(add); return sum(VP.get(c,0)*n for c,n in d.items())+s.tok[p]+d['Gardens']*(sum(d.values())//10)+d['Duke']*d['Duchy']
  def ends(s,buy): left=s.sup.copy(); left.subtract(buy); return left['Province']<=0 or left['Colony']<=0 or sum(q<=0 for q in left.values())>=4
  def wins(s,p,add=()): me=(-s.score(p,add),s.turns[p]); return all(me<=(-s.score(o),s.turns[o]) for o in s.N if o!=p)
  def safe(s,p,o):
    "Leaves out gains that would end the game while this player is not winning."
    if s.over(): return o
    out=[]
    for c in o:
      if s.ends([c]) and not s.wins(p,[c]): s.held.append((s.t,p,c))
      else: out.append(c)
    return out
  def finisher(s,p):
    "Buys that end the game at once with this player winning."
    if s.over() or s.debt[p]>0: return None
    o=[c for c in s.buyable(p) if c in('Colony','Province') or s.sup[c]<=s.bu]; b=min(s.bu,5)
    def go(ix,l,co):
      if l and s.ends(l) and s.wins(p,l): return l
      if len(l)==b: return None
      for j in range(ix,len(o)):
        k=s.cost(o[j])
        if k<=co and l.count(o[j])<s.sup[o[j]]:
          z=go(j,l+[o[j]],co-k)
          if z: return z
    o.sort(key=lambda c:-VP.get(c,0)); return go(0,[],s.co)
  def buyable(s,p): return s.opts(lambda c:s.cost(c)<=s.co and not(c=='Grand Market' and 'Copper' in s.inplay(p)) and c not in('Curse','Copper') and not(c=='Siren' and not any(A(x) and base(x)<=4 for x in s.H[p])))
  def prog(s): return max(1-s.sup['Colony']/12,1-s.sup['Province']/15,s.empty()/4,(s.t-4)/22)
  def late(s): return s.prog()>=.6
  def want(s,p,o):
    if s.over():
      v=[c for c in o if s.score(p,[c])>s.score(p)]; return max(v,key=lambda c:s.score(p,[c])) if v else None
    o=s.safe(p,o); g=s.prog(); cc,pc=STRAT[s.strat[p]][1]; n=s.own(p); inp=s.inplay(p); lead=max(s.score(q) for q in s.N if q!=p)
    if 'Mint' in o and any(s.T(c) and base(c)>=3 for c in inp): o=[c for c in o if c!='Mint']
    for c,at in(('Colony',cc),('Province',pc)):
      if c not in o: continue
      if s.sup[c]==2 and s.score(p,[c])<lead: s.passed.append((s.t,p,c,'left the last but one, because someone ahead could take the last')); continue
      if g<at:
        if s.buying: s.passed.append((s.t,p,c,'still building'))
        continue
      if c=='Province' and 'Platinum' in o and g<.5: continue
      return c
    if 'Platinum' in o and g<.75: return 'Platinum'
    good=[c for c,k in s.plan[p] if c in o and n[c]<k]; vp=[c for c in good if WHERE.get(c)=='vp' or c=='Duchy']
    if 'Siren' in good and s.buying and s.co<6: return 'Siren'
    if vp and s.strat[p]=='Rush' and g>.15: return vp[0]
    if g>=.7 and 'Duchy' in o: return 'Duchy'
    rich=[c for c in good if s.cost(c)>=5 or base(c)>=5]
    if s.strat[p]=='Big Money' and 'Gold' in o and n['Gold']<3: return 'Gold'
    if rich: return rich[0]
    if 'Gold' in o: return 'Gold'
    if good: return good[0]
    if g>=.85 and 'Estate' in o: return 'Estate'
    if 'Silver' in o and n['Silver']<(6 if s.strat[p] in('Big Money','Attacker') else 4)+(s.t>10)*2: return 'Silver'
  def pickgain(s,p,o):
    if not o: return None
    return s.want(p,o) or max(s.safe(p,o) or o,key=lambda c:(s.worth(c),c))
  def junk(s,p,c):
    if c=='Curse': return True
    if c in LOOT: return False
    if any(x=='Gardens' for x,_ in s.plan[p]): return False
    if c=='Estate': return s.prog()<.7
    return c=='Copper' and s.prog()<.7 and sum(COIN[x]*n for x,n in s.own(p).items() if s.T(x))>8
  def types(s,x): return sum(map(bool,(A(x),s.T(x),V(x),ATT(x),CARDS[x]['re'],x in DUR,x=='Curse',x=='Flagship',x in LOOT)))
  # --- gaining and trashing
  def tr(s,p,c,why): super().tr(p,c,why); s.egg(p,c)
  def away(s,p,x,act,why):
    super().away(p,x,act,why)
    if act=='TRASH': s.egg(p,x)
  def egg(s,p,c):
    if c=='Jewelled Egg': s.stats['Jewelled Egg loot']+=1; s.loot(p,c)
  def loot(s,p,why,to=None):
    if not s.lootpile: return
    c=s.lootpile.pop(); s.total+=1; (s.H if to=='HAND' else s.X)[p].append(c); s.ev(p,'GAIN',c,'NON_SUPPLY',to,why); s.stats['Loot gained']+=1; s.after(p,c); return c
  def gain(s,p,c,why,to=None,act='GAIN',frm='SUPPLY'):
    was=s.sup[c]
    if not super().gain(p,c,why,to,act,frm): return False
    if frm=='SUPPLY' and was==1 and s.sup[c]==0:
      for o in s.N:
        for w in s.fire(o,'Search'):
          if w[1] in s.P[o]: s.P[o].remove(w[1]); s.trash.append('Search'); s.ev(o,'TRASH','Search','IN_PLAY',None,'Search'); s.loot(o,'Search'); s.stats['Search loot']+=1
    s.after(p,c); return True
  def after(s,p,c):
    X=s.X[p]; me=p==s.a; H=s.H[p]
    if me and s.cost(c)==5: s.five=True
    if c=='Siren' and c in X:
      l=[x for x in H if A(x) and base(x)<=4]
      if l: s.tr(p,min(l,key=base),c)
      else: X.remove(c); s.trash.append(c); s.ev(p,'TRASH',c,'DISCARD',None,c)
    if s.T(c):
      for _ in s.fire(p,'Secluded Shrine'):
        for x in sorted([x for x in H if s.junk(p,x)],key=s.worth)[:2]: s.tr(p,x,'Secluded Shrine'); s.stats['Secluded Shrine trash']+=1
      if s.cost(c)>=5:
        for o in s.N:
          for _ in s.fire(o,'Cutthroat'): s.stats['Cutthroat loot']+=1; s.stats["Cutthroat loot on another player's turn"]+=o!=s.a; s.loot(o,'Cutthroat')
      if me and s.road and c in X and c not in('Cage','Crucible'): s.road-=1; X.remove(c); s.stats['Mining Road plays']+=1; s.put(p,c,'DISCARD','Mining Road')
    if A(c) and me:
      for _ in s.fire(p,'Abundance'): s.bu+=1; s.co+=3; s.stats['Abundance pays']+=1
    if V(c):
      for w in s.fire(p,'Cage'):
        if w[1] in s.P[p]: s.P[p].remove(w[1]); s.trash.append('Cage'); s.ev(p,'TRASH','Cage','IN_PLAY',None,'Cage')
        s.stats['Cage opens']+=1
        for b in w[2]: s.endhand.append((p,b))
      for o in s.N:
        if 'Mapmaker' in s.H[o]: s.H[o].remove('Mapmaker'); s.stats['Mapmaker reaction']+=1; s.put(o,'Mapmaker','HAND')
    if c in DUR and 'Stowaway' in s.K:
      for o in s.N:
        if 'Stowaway' in s.H[o]: s.H[o].remove('Stowaway'); s.stats['Stowaway reaction']+=1; s.put(o,'Stowaway','HAND')
    if c=='Gondola' and me:
      l=[x for x in H if A(x) and s.useful(p,x)]
      if l: x=max(sorted(l),key=base); H.remove(x); s.stats['Gondola plays']+=1; s.put(p,x,'HAND',c)
    if c=='Buried Treasure' and me and c in X: X.remove(c); s.stats['Buried Treasure plays']+=1; s.put(p,c,'DISCARD')
    if c=='Doubloons': s.gain(p,'Gold',c)
    if c=='Wealthy Village' and len({x for x in s.inplay(p) if s.T(x)})>=3: s.stats['Wealthy Village loot']+=1; s.loot(p,c)
    if me and s.insig and c in X and not s.green(c) and c not in('Curse','Copper'): X.remove(c); s.D[p].append(c); s.ev(p,'TOPDECK',c,'DISCARD','DECK_TOP','Insignia')
  def aside(s,p,x,why,frm='HAND'):
    if frm=='HAND': s.H[p].remove(x)
    b=[why,x]; s.B[p].append(b); s.ev(p,'SET_ASIDE',x,frm,None,why); s.stats['Set aside by '+why]+=1; return b
  def fetch(s,p,b): s.B[p]=[y for y in s.B[p] if y is not b]; s.H[p].append(b[1]); s.ev(p,'DRAW',b[1],'SET_ASIDE',None,b[0])
  # --- playing
  def hit(s,c):
    out=[]
    for o in super().hit(c):
      if 'Shield' in s.H[o]: s.ev(o,'REVEAL','Shield','HAND',None,'Shield'); s.stats['Shield block']+=1
      else: out.append(o)
    return out
  def put(s,p,c,frm,why=None):
    i=I(c); s.P[p].append(i); s.ev(p,'PLAY',c,frm,None,why); s.stats['play '+c]+=1
    first=p==s.a and s.first is None
    if first: s.first=c
    if p!=s.a:
      if c in DUR: i.on=True; s.ev(p,'STAY_IN_PLAY',c)
      else: i.off=True
    s.do(p,i)
    if first and s.T(c):
      for w in s.fire(p,'Landing Party'):
        if w[1] in s.P[p]: s.P[p].remove(w[1]); s.D[p].append('Landing Party'); s.ev(p,'TOPDECK','Landing Party','IN_PLAY','DECK_TOP','Landing Party'); s.stats['Landing Party returns']+=1
    return i
  def do(s,p,i):
    c=i.c; mine=A(c) and p==s.a and not(c=='Spell Scroll'); hv,b=0,s.co; fl=[]
    if mine:
      hv,s.hv=s.hv,0
      if c!='Flagship': fl=s.fire(p,'Flagship')
    if c in NEW: s.new(p,i)
    else: super().do(p,i)
    if mine:
      if hv and s.co>b: s.co+=hv; s.stats['Harbor Village coin']+=hv
      for w in fl: w[1].kids.append(i); s.stats['Flagship repeats']+=1; s.hist.append((s.t,p,'Flagship',c,2)); s.again(p,i,'Flagship')
      if any(p in h for _,h in s.frig):
        while len(s.H[p])>4: s.disc(p,s.least(s.H[p],True),'Frigate'); s.stats['Frigate discard']+=1
  def useful(s,p,c,held=True):
    if c not in NEW: return super().useful(p,c,held)
    H=s.H[p][:]
    if held: H.remove(c)
    j=sum(s.junk(p,x) for x in H)
    if c=='Moneylender': return 'Copper' in H
    if c in('Enlarge','Maroon'): return bool(H) and (j>0 or c=='Enlarge' and any(3<=base(x)<=7 for x in H))
    if c=='Rice Broker': return j>0
    if c=='Grotto': return any(s.green(x) or x in('Curse','Copper') for x in H)
    if c=='Craftsman': return s.debt[p]==0 and s.prog()<.8
    if c=='First Mate': return True
    if c=='Snake Witch': return True
    return True
  def act(s,p):
    "Keeps one cheap Action in hand when it is needed to buy a Siren."
    H=s.H[p]; l=[x for x in H if A(x)]
    if 'Siren' in s.K and len(l)==1 and base(l[0])<=4 and l[0]!='Siren' and 3<=s.est(p)<=5 and s.own(p)['Siren']<dict(s.plan[p]).get('Siren',0): return None
    return super().act(p)
  def forge(s,p):
    "Never trades away points, and never ends a game this player would lose."
    H=s.H[p]; best=(1,None,None)
    for n in range(1,len(H)+1):
      for ix in engine.itertools.combinations(range(len(H)),n):
        l=[H[i] for i in ix]; k=sum(s.cost(x) for x in l); lost=sum(-3 if s.junk(p,x) else s.worth(x)*1.3 for x in l); vp=sum(VP.get(x,0) for x in l if x!='Estate')
        for g in s.opts(lambda z:s.cost(z)==k and z!='Curse'):
          if vp>VP.get(g,0) or s.ends([g]) and not s.over() and not s.wins(p,[g]): continue
          v={'Colony':26,'Province':12,'Platinum':14}.get(g,s.worth(g) if g not in('Estate','Copper') else 0)-lost
          if v>best[0]: best=(v,l,g)
    return best
  def upgrade(s,p,c,up):
    H=s.H[p]
    if H:
      j=[x for x in H if s.junk(p,x)]; big=[x for x in H if base(x) in(6,7) and not A(x) and s.prog()>.4]; x=big[0] if big else s.least(j or H); k=s.cost(x); s.tr(p,x,c); y=s.pickgain(p,s.opts(lambda z:s.cost(z)<=k+up and z!='Curse'))
      if y: s.gain(p,y,c)
  def new(s,p,i):
    c=i.c; H=s.H[p]; d=lambda n:s.draw(p,n,c); isT=s.T(c)
    if A(c) and not isT: a,co,b,n=GIVE.get(c,(0,0,0,0)); s.np+=p==s.a; s.ac+=a; s.co+=co; s.bu+=b; d(n)
    elif isT: s.co+=COIN[c]
    foes=s.hit(c) if ATT(c) else []
    if c in('Siren','Trickster'):
      for o in foes: s.gain(o,'Curse',c)
      if c=='Siren': s.later(p,i,'siren')
      else: s.trick+=1
    elif c in('Cutthroat','Samurai'):
      for o in foes:
        while len(s.H[o])>3: s.disc(o,s.least(s.H[o],True),c)
      s.watcher(p,i)
    elif c in('Search','Secluded Shrine','Flagship','Abundance','Landing Party','Endless Chalice'):
      s.watcher(p,i)
      if c=='Endless Chalice': s.bu+=1
    elif c=='Pawn':
      if s.ac==0 and any(A(x) for x in H): d(1); s.ac+=1
      else: s.bu+=1; s.co+=1
    elif c=='Moneylender':
      if 'Copper' in H: s.tr(p,'Copper',c); s.co+=3
    elif c=='Grotto':
      l=sorted([x for x in H if s.green(x) or x in('Curse','Copper')],key=s.worth)[:4]; bs=[s.aside(p,x,c) for x in l]
      if bs: s.later(p,i,'grotto',bs)
    elif c=='Cage':
      l=sorted([x for x in H if A(x) or s.T(x)] or H,key=s.worth)[::-1][:4]; bs=[s.aside(p,x,c) for x in l]; s.watcher(p,i,bs)
    elif c=='Shaman':
      j=[x for x in H if s.junk(p,x)]
      if j: s.tr(p,s.least(j),c)
    elif c=='Stowaway': s.later(p,i,'draw',2)
    elif c=='Taskmaster': s.tasks.append(i)
    elif c=='Cabin Boy': s.later(p,i,'cabin')
    elif c=='Fortune Hunter':
      top=s.look(p,3); t=[x for x in top if s.T(x) and x!='Curse' and x not in('Cage','Crucible')]; x=max(sorted(t),key=lambda x:COIN[x]) if t else None
      if x: top.remove(x)
      s.back(p,top,c)
      if x: s.put(p,x,'DECK',c)
    elif c=='Harbor Village': s.hv+=1
    elif c=='Mapmaker':
      top=sorted(s.look(p,4),key=lambda x:(not s.green(x) and x!='Curse',s.worth(x)))[::-1]
      for x in top[:2]: H.append(x); s.ev(p,'DRAW',x,'DECK',None,c)
      for x in top[2:]: s.away(p,x,'DISCARD',c)
    elif c in('Maroon','Rice Broker'):
      if H:
        j=[x for x in H if s.junk(p,x)]; x=s.least(j or H); s.tr(p,x,c)
        d(2*s.types(x) if c=='Maroon' else 2*s.T(x)+5*A(x))
    elif c=='Swamp Shacks': d(len(s.P[p])//3)
    elif c=='Tools':
      o=sorted({x for q in s.N for x in s.inplay(q) if s.sup[x]>0 and x!='Copper'})
      if o: x=s.pickgain(p,o); s.gain(p,x,c); s.stats['Tools gain']+=1
    elif c=='Crew': s.later(p,i,'crew')
    elif c=='Enlarge': s.upgrade(p,c,2); s.later(p,i,'enlarge')
    elif c=='First Mate':
      l=Counter(x for x in H if A(x) and x!=c and s.useful(p,x)); x=max(sorted(l),key=lambda x:(l[x],base(x))) if l else None
      while x and x in H: H.remove(x); s.stats['First Mate plays']+=1; s.put(p,x,'HAND',c)
      d(max(0,6-len(H)))
    elif c=='Frigate': s.frig.append((p,set(foes))); s.later(p,i,'none')
    elif c=='Longship': s.later(p,i,'draw',2)
    elif c=='Mining Road': s.road+=1
    elif c=='Pilgrim':
      if H: t=[x for x in H if A(x)] if not s.ac else []; x=max(sorted(t),key=s.worth) if t else s.least(H); H.remove(x); s.D[p].append(x); s.ev(p,'TOPDECK',x,'HAND','DECK_TOP',c)
    elif c=='Quartermaster': s.watcher(p,i)
    elif c=='Aristocrat':
      n=s.inplay(p).count(c); k=(n-1)%4 if n<=8 else None
      if k==0: s.ac+=3
      elif k==1: d(3)
      elif k==2: s.co+=3
      elif k==3: s.bu+=3
    elif c=='Snake Witch':
      if len(set(H))==len(H) and s.prog()<.6 and any(s.sup['Curse'] for _ in [0]) and i in s.P[p]:
        for x in H: s.ev(p,'REVEAL',x,'HAND',None,c)
        s.P[p].remove(i); s.sup[c]+=1; s.ev(p,'RETURN',c,'IN_PLAY',None,c); s.stats['Snake Witch returned']+=1
        for o in foes: s.gain(o,'Curse',c)
    elif c=='Craftsman':
      y=s.pickgain(p,s.upto(5)); s.debt[p]+=2; s.stats['Debt taken']+=2
      if y: s.gain(p,y,c)
    # Treasures
    elif c=='Crucible':
      if H: j=[x for x in H if s.junk(p,x)]; x=s.least(j or H); s.co+=s.cost(x); s.tr(p,x,c)
    elif c=='Gondola':
      if s.est(p)>=11 or s.est(p)<3: s.later(p,i,'coin',2)
      else: s.co+=2
    elif c=='Rope': s.bu+=1; s.later(p,i,'rope')
    elif c=='Buried Treasure': s.later(p,i,'buried')
    elif c=='Jewelled Egg': s.bu+=1
    elif c=='Figurine':
      d(2); l=[x for x in H if A(x)]
      if l: s.disc(p,min(l,key=base),c); s.bu+=1; s.co+=1
    elif c=='Pendant': s.co+=len({x for x in s.inplay(p) if s.T(x)})
    elif c=='Rice': s.bu+=1; s.co+=len({t for x in s.inplay(p) for t,f in zip('ATVXRDCF',(A(x),s.T(x),V(x),ATT(x),CARDS[x]['re'],x in DUR,x=='Curse',x=='Flagship')) if f})
    elif c=='Pickaxe':
      if H:
        l=[x for x in H if base(x)>=3 and not V(x)]; x=min(l,key=lambda x:(base(x),x)) if l else s.least(H); k=s.cost(x); s.tr(p,x,c)
        if k>=3: s.stats['Pickaxe loot']+=1; s.loot(p,c,'HAND')
    elif c=='Silver Mine':
      o=s.safe(p,s.opts(lambda z:s.T(z) and z!='Curse' and s.cost(z)<s.cost(c)))
      if o: s.gain(p,max(o,key=lambda z:(COIN[z],base(z))),c,'HAND')
    elif c=='Sack of Loot': s.bu+=1; s.loot(p,c)
    elif c=="King's Cache":
      l=[x for x in H if s.T(x) and x not in DUR]
      if l:
        x=max(sorted(l),key=lambda x:COIN[x]); H.remove(x); k=s.put(p,x,'HAND',c); s.again(p,k,c); s.again(p,k,c); s.stats['x3 '+x]+=1; s.hist.append((s.t,p,c,x,3))
    elif c=='Amphora':
      if s.est(p)>=8: s.later(p,i,'buried')
      else: s.bu+=1; s.co+=3
    elif c=='Figurehead': s.later(p,i,'draw',2)
    elif c=='Hammer': y=s.pickgain(p,s.upto(4)); y and s.gain(p,y,c)
    elif c=='Insignia': s.insig=True
    elif c=='Jewels': s.bu+=1; s.later(p,i,'jewels')
    elif c=='Orb':
      l=[x for x in s.X[p] if (s.T(x) and COIN[x]>3) or x in('Witch','Trickster')]
      if l: x=l[0]; s.X[p].remove(x); s.put(p,x,'DISCARD',c)
      else: s.bu+=1; s.co+=3
    elif c=='Prize Goat':
      s.bu+=1; j=[x for x in H if s.junk(p,x)]
      if j: s.tr(p,s.least(j),c)
    elif c=='Puzzle Box':
      s.bu+=1; l=[x for x in H if A(x)]
      if l: s.endhand.append((p,s.aside(p,max(sorted(l),key=s.worth),c)))
    elif c=='Sextant':
      s.bu+=1; keep=[]
      for x in s.look(p,5): s.away(p,x,'DISCARD',c) if s.green(x) or x in('Curse','Copper') else keep.append(x)
      s.back(p,keep,c)
    elif c=='Shield': s.bu+=1
    elif c=='Spell Scroll':
      if i in s.P[p]: s.P[p].remove(i); s.trash.append(c); s.ev(p,'TRASH',c,'IN_PLAY',None,c)
      y=s.pickgain(p,s.upto(6))
      if y and s.gain(p,y,c) and y in s.X[p] and (s.T(y) or A(y) and s.useful(p,y,False)): s.X[p].remove(y); s.put(p,y,'DISCARD',c)
    elif c=='Staff':
      s.bu+=1; l=[x for x in H if A(x) and s.useful(p,x)]
      if l: x=max(sorted(l),key=base); H.remove(x); s.put(p,x,'HAND',c)
    elif c=='Sword':
      s.bu+=1
      for o in foes:
        while len(s.H[o])>4: s.disc(o,s.least(s.H[o],True),c)
    elif c not in GIVE and c not in COIN: raise SystemExit('no rule '+c)
  def start(s,p):
    s.frig=[f for f in s.frig if f[0]!=p]; mine=[j for j in s.next[p] if j[1]=='my']; s.next[p]=[j for j in s.next[p] if j[1]!='my']; H=s.H[p]; super().start(p)
    for c,_,(f,i,*z) in mine:
      if f=='draw': s.draw(p,z[0],c)
      elif f=='coin': s.co+=z[0]
      elif f=='buried': s.bu+=1; s.co+=3
      elif f=='siren': s.draw(p,max(0,8-len(H)),c)
      elif f=='grotto':
        for b in z[0]: s.B[p]=[y for y in s.B[p] if y is not b]; s.X[p].append(b[1]); s.ev(p,'DISCARD',b[1],'SET_ASIDE',None,c)
        s.draw(p,len(z[0]),c)
      elif f=='enlarge': s.upgrade(p,c,2)
      elif f=='task': s.ac+=1; s.co+=1; s.tasks.append(i); s.stats['Taskmaster repeats']+=1
      elif f=='rope':
        s.draw(p,1,c); j=[x for x in H if s.junk(p,x)]
        if j: s.tr(p,s.least(j),c)
      elif f=='cabin':
        o=s.safe(p,s.opts(lambda x:x in DUR and base(x)>=5)) if s.prog()<.6 else []
        if o and i in s.P[p]: s.P[p].remove(i); s.trash.append(c); s.ev(p,'TRASH',c,'IN_PLAY',None,c); s.gain(p,max(o,key=lambda x:(x in dict(s.plan[p]),base(x))),c)
        else: s.co+=2
      elif f in('crew','jewels') and i in s.P[p]:
        s.P[p].remove(i); top=f=='crew'; s.D[p].append(c) if top else s.D[p].insert(0,c); s.ev(p,'TOPDECK',c,'IN_PLAY','DECK_TOP' if top else 'DECK_BOTTOM',c)
    if 'Shaman' in s.K:
      l=[x for x in s.trash if s.cost(x)<=6 and x not in LOOT and x not in getattr(s,'NOG',())]
      if l: x=max(sorted(l),key=s.worth); s.gain(p,x,'Shaman',None,'GAIN','TRASH'); s.stats['Shaman gain']+=1
    for w in list(s.watch[p]):
      if w[0]=='Samurai': s.co+=1
      if w[0]=='Endless Chalice': s.co+=1; s.bu+=1
      if w[0]=='Quartermaster':
        mat=[b for b in s.B[p] if b[0]=='Quartermaster']
        if len(mat)>=2 or mat and s.prog()>.7: s.fetch(p,max(mat,key=lambda b:s.worth(b[1])))
        else:
          y=s.pickgain(p,s.upto(4))
          if y and s.gain(p,y,'Quartermaster','SET_ASIDE'):
            b=next((b for b in s.B[p][::-1] if b==['Blockade',y]),None)
            if b: b[0]='Quartermaster'; s.stats['Set aside by Quartermaster']+=1
            else: s.stats['Quartermaster card moved by Prophecy']+=1
  PRI=['Spell Scroll','Silver Mine','Pickaxe','Crucible','Tools','Anvil','Investment','Figurine','Orb','Quarry','Crystal Ball','War Chest','Sack of Loot','Collection','Astrolabe','Hammer','Staff','Insignia','Abundance','Rope','Buried Treasure']
  def treasures(s,p):
    H=s.H[p]; skip=False
    if 'Grand Market' in s.K and any(c=='Grand Market' and s.own(p)[c]<k for c,k in s.plan[p]) and s.sup['Grand Market']: e=s.est(p); skip=6<=e-H.count('Copper') and e<9
    end=('Bank','Pendant','Rice','Cage')
    while True:
      no=lambda c:c=='Copper' and skip or c=='Investment' and not any(s.junk(p,x) for x in H) or c=='Crucible' and not any(s.junk(p,x) for x in H) or c=='Pickaxe' and (len(H)<2 or not any(s.junk(p,x) or x=='Silver' or x=='Jewelled Egg' for x in H)) or c=='Cage' and (len(H)<2 or s.prog()>.8) or c=='Curse' and False
      l=[c for c in H if s.T(c) and not no(c)]
      if not l: break
      m=next((c for c in('Tiara',"King's Cache") if c in l),None); f=[c for c in s.PRI if c in l]; rest=[c for c in l if c not in end and c not in('Tiara',"King's Cache")]
      if f: c=f[0]
      elif m and (l.count(m)>1 or 'Bank' not in l or not rest): c=m
      elif rest: c=max(sorted(rest),key=lambda c:COIN[c])
      else: c=min(l,key=lambda c:end.index(c) if c in end else -1)
      H.remove(c); s.put(p,c,'HAND')
  def turn(s,p,x=0):
    s.reset(p); s.x=x; H=s.H[p]; s.turns[p]+=not x
    if H: s.calls.append(['log_starting_hand',dict(player_identifier=p,turn_number=s.t,hand=dict(Counter(H)),**s.ctx())])
    s.start(p)
    while s.ac>0 and (c:=s.act(p)): s.play(p,c)
    s.buying=True; s.treasures(p); s.best=max(getattr(s,'best',(0,)),(s.co,s.t,p)); pay=min(s.co,s.debt[p]); s.debt[p]-=pay; s.co-=pay; was=s.over()
    while s.bu>0 and not s.debt[p]:
      f=s.finisher(p)
      if f: c=f[0]; s.closer='on purpose'
      else: c=s.want(p,s.buyable(p))
      if not c: break
      s.stats['Peddler cheap']+=c=='Peddler' and s.cost(c)<=4; s.bu-=1; s.co-=s.cost(c); s.gain(p,c,None,None,'BUY')
      while H and any(c in H and s.T(c) for c in LOOT) and False: pass
      pay=min(s.co,s.debt[p]); s.debt[p]-=pay; s.co-=pay
    if not s.greened:
      for i in [i for i in s.P[p] if i.c=='Treasury']: s.P[p].remove(i); s.D[p].append('Treasury'); s.ev(p,'TOPDECK','Treasury','IN_PLAY','DECK_TOP','Treasury')
    s.buying=False
    if s.five:
      for i in s.tasks: s.later(p,i,'task')
    for c,n in Counter(H).items(): s.ev(p,'CLEANUP',c,'HAND',None,None,n)
    for _ in range(s.trick):
      l=[i for i in s.P[p] if s.T(i.c) and not i.stays(s.P[p])]
      if l: i=max(l,key=lambda i:(COIN[i.c],i.c)); s.P[p].remove(i); s.endhand.append((p,s.aside(p,i.c,'Trickster','IN_PLAY')))
    stay=[i for i in s.P[p] if i.stays(s.P[p])]
    for c,n in Counter(i.c for i in stay).items(): s.ev(p,'STAY_IN_PLAY',c,None,None,None,n)
    s.X[p]+=H[:]+[i.c for i in s.P[p] if i not in stay]; H.clear(); s.P[p]=stay; s.lastg[p]=s.mygains
    for o in s.others(): s.X[o]+=[i.c for i in s.P[o] if i.off and not i.stays(s.P[o])]; s.P[o]=[i for i in s.P[o] if not(i.off and not i.stays(s.P[o]))]
    extra=s.outp; s.br=s.qr=0; H+=[c for c in (s.pop(p) for _ in range(3 if extra else 5)) if c]
    for o,b in s.endhand: s.fetch(o,b)
    s.flush()
    assert sum(s.sup.values())+len(s.trash)+sum(sum(s.own(q).values()) for q in s.N)==s.total and min(s.sup.values())>=0
    return extra
  def run(s):
    for s.t in range(1,61):
      for p in s.N:
        e=s.turn(p)
        if s.over(): return s.done(p)
        if e:
          s.stats['Outpost turn']+=1; s.turn(p,1)
          if s.over(): return s.done(p)
    return None
  def done(s,p):
    super().done(p); e=[c for c,q in s.sup.items() if not q]; s.why='Colonies ran out' if 'Colony' in e else 'Provinces ran out' if 'Province' in e else 'four Supply piles ran out'
    if 'Colony' in e and 'Province' in e: s.why='Colonies and Provinces ran out'
    s.empt=e; s.closer=s.closer or 'not planned'; return s
def play(a):
  no,K,seed=a; g=Smart(no,K,seed).run(); 
  if not g: return no,None
  gone=f" ({', '.join(g.empt)})" if g.why.startswith('four') else ''
  st=', '.join(f'{p} {g.strat[p]}' for p in g.N)
  note=f"SIMULATED game: played out by a script with computer-chosen strategies ({SCRIPT} game {no+1}, seed {seed}); not observed real play. Strategies: {st}. Ended on turn {g.t}, on {g.last}'s turn: {g.why}{gone}."
  held=[]; [held.append(h) for h in g.held if h not in held]; pas=[]; [pas.append(h) for h in g.passed if h not in pas]
  return no,dict(start=dict(player_names=g.N,uses_platinum_colony=True,expansion_set=' + '.join(sorted({CARDS[c]['set'] for c in K})),notes=note),kingdom=K,calls=g.calls,finish=dict(winner_identifier=g.win,final_scores=g.vp,placements=g.pl,final_decks=g.decks),turns=dict(g.turns),seed=seed,hist=g.hist,stats={k:v for k,v in g.stats.items() if v},best=g.best,strat=g.strat,plan=g.plan,why=g.why,empty=g.empt,last=g.last,t=g.t,closer=g.closer,held=held,passed=pas,sup={c:g.sup[c] for c in('Colony','Province')})
