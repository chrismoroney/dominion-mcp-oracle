"""The base game engine, with every Base, Intrigue, Prosperity and Seaside card."""
import json,random,sys,itertools
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path; S=str(Path(__file__).parent/'data'); CARDS=json.load(open(S+'/cards_base.json'))
A=lambda c:CARDS[c]['a']; V=lambda c:CARDS[c]['v']; ATT=lambda c:CARDS[c]['at']; base=lambda c:CARDS[c]['cost']
COIN={c:d['pc'] for c,d in CARDS.items() if d['t']}|{'Curse':1}
VP=dict(Estate=1,Duchy=3,Province=6,Colony=10,Curse=-1,Nobles=2,Harem=2,Island=2,Mill=1)
NAMES=['P001','P005','P003','P002','P004']
DUR={'Astrolabe','Blockade','Caravan','Corsair','Fishing Village','Haven','Lighthouse','Merchant Ship','Monkey','Outpost','Pirate','Sailor','Sea Witch','Tactician','Tide Pools','Wharf'}
MULTI={'Throne Room':2,"King's Court":3}; WV="Worker's Village"; KC="King's Court"
P5=lambda *a:dict(zip(NAMES,a))
GAMES=[
 ([KC,'Bridge',WV,'Smithy','Monument','Courtyard','Lookout','Chapel','Caravan','Militia'],P5([(KC,2),('Bridge',4),(WV,3),('Chapel',1)],[(KC,2),('Monument',3),(WV,3),('Lookout',1)],[('Smithy',2),(WV,2),(KC,1),('Militia',1)],[('Caravan',4),(KC,2),('Bridge',2),('Courtyard',1)],[('Monument',3),(KC,1),('Smithy',1),(WV,3),('Militia',1)])),
 (['Tiara','Bank','Festival','Laboratory','Crystal Ball','Harem','Steward','Warehouse','Astrolabe','Masquerade'],P5([('Bank',4),('Tiara',2),('Steward',1)],[('Tiara',3),('Bank',2),('Astrolabe',2)],[('Laboratory',4),('Tiara',1),('Bank',2),('Masquerade',1)],[('Festival',2),('Crystal Ball',3),('Harem',2),('Tiara',1)],[('Crystal Ball',2),('Bank',3),('Tiara',2),('Warehouse',1)])),
 (['Throne Room','Village','Witch','Moat','Conspirator','Merchant Ship','Cellar','Bishop','Swindler','Fishing Village'],P5([('Witch',2),('Throne Room',2),('Village',2)],[('Merchant Ship',3),('Throne Room',2),('Fishing Village',2)],[('Bishop',3),('Throne Room',2),('Village',2),('Moat',1)],[('Conspirator',4),('Throne Room',2),('Village',2),('Cellar',1)],[('Swindler',2),('Witch',1),('Throne Room',1),('Fishing Village',2),('Moat',1)])),
 (['Tactician','Vault','City','Wharf','Library','Diplomat','Cutpurse','Shanty Town','Island','Mint'],P5([('Tactician',1),('Vault',2),('City',2)],[('Wharf',2),('City',4),('Cutpurse',1)],[('Library',2),('Shanty Town',2),('Cutpurse',2),('City',2)],[('Mint',1),('Vault',2),('Island',2),('Diplomat',1)],[('Diplomat',3),('Wharf',2),('Tactician',1),('Shanty Town',1)])),
 (['Gardens','Workshop','Ironworks','Bureaucrat','Mining Village','Investment','Collection','Sea Chart','Trading Post','Native Village'],P5([('Workshop',3),('Gardens',6),('Ironworks',1)],[('Collection',3),('Ironworks',2),('Mining Village',5),('Sea Chart',2)],[('Bureaucrat',3),('Gardens',5),('Workshop',1)],[('Investment',2),('Trading Post',1),('Mining Village',2)],[('Native Village',2),('Collection',2),('Mining Village',4),('Sea Chart',3)])),
 (['Minion','Treasury','Grand Market','Harbinger','Sentry','Upgrade','Peddler','Haven','Sailor','Blockade'],P5([('Minion',5),('Harbinger',1)],[('Grand Market',3),('Treasury',3),('Sentry',1)],[('Peddler',4),('Upgrade',2),('Harbinger',2),('Treasury',2)],[('Sailor',2),('Haven',2),('Blockade',2),('Minion',2)],[('Sentry',2),('Peddler',3),('Sailor',1),('Haven',1),('Blockade',1)])),
 (['Duke','Hoard','Baron','Remodel','Expand','Salvager','Treasure Map','Watchtower','Merchant','Replace'],P5([('Duchy',6),('Duke',6),('Baron',1),('Merchant',1)],[('Hoard',3),('Merchant',3),('Salvager',1)],[('Treasure Map',4),('Expand',1),('Merchant',1),('Watchtower',1)],[('Replace',2),('Remodel',1),('Watchtower',1),('Merchant',1)],[('Expand',2),('Remodel',1),('Baron',1),('Hoard',1),('Watchtower',1)])),
 (['Torturer','Council Room','Nobles','Secret Passage','Quarry','Clerk','Outpost','Lighthouse','Vassal','Mill'],P5([('Nobles',4),('Quarry',2),('Secret Passage',2)],[('Torturer',2),('Lighthouse',2),('Nobles',2)],[('Council Room',2),('Clerk',2),('Lighthouse',1),('Nobles',1)],[('Outpost',2),('Secret Passage',3),('Vassal',1),('Mill',2)],[('Clerk',2),('Outpost',1),('Vassal',2),('Mill',3),('Quarry',1)])),
 (['Pirate','Corsair','Mine','Bandit','Charlatan','War Chest','Smugglers','Patrol','Wishing Well','Poacher'],P5([('Pirate',2),('Mine',1),('Poacher',2)],[('Corsair',2),('Wishing Well',2),('Poacher',2)],[('Charlatan',2),('Smugglers',1),('Poacher',2)],[('War Chest',3),('Patrol',1),('Smugglers',1),('Pirate',1)],[('Bandit',2),('Pirate',1),('Mine',1),('Wishing Well',3)])),
 (['Artisan','Lurker','Courtier','Forge','Magnate','Rabble','Anvil','Monkey','Tide Pools','Sea Witch'],P5([('Forge',1),('Artisan',1),('Monkey',2),('Tide Pools',1)],[('Sea Witch',2),('Tide Pools',1),('Anvil',1)],[('Magnate',2),('Anvil',2),('Artisan',1)],[('Lurker',2),('Artisan',2),('Rabble',1),('Monkey',1)],[('Courtier',2),('Rabble',1),('Tide Pools',2),('Lurker',1)])),
]
# Combos that must happen at least once in the recorded game (counted in stats).
NEED=[['x3 Bridge','x3 Monument','x3 Smithy',"x3 King's Court"],['x2 Bank','x2 Platinum'],['x2 Witch','x2 Merchant Ship','x2 Bishop','x2 Conspirator'],['Diplomat reaction','Vault swap','City level 2','Tactician discards'],['Collection token','Investment tokens'],['Peddler cheap','Sailor plays','Blockade curse'],['Treasure Map gold','Hoard gold','Duke scored','Watchtower trash'],['Outpost turn','Clerk at start','Vassal plays','Lighthouse block'],['Pirate reaction','Corsair trash','Curse played','Bandit trash'],['Monkey draw','Lurker gain','Forge big','Anvil gain']]
OUT={'Market','Pawn','Moneylender','Bazaar'}
FIRST=['Village',WV,'Fishing Village','City','Mining Village','Native Village','Festival','Laboratory','Caravan','Grand Market','Treasury','Peddler','Sentry','Merchant','Harbinger','Sea Chart','Wishing Well','Secret Passage','Haven','Sailor','Poacher','Upgrade','Mill','Lighthouse','Lookout','Tide Pools','Warehouse','Cellar','Lurker','Shanty Town','Minion']
LAST=['Conspirator','Treasure Map','Sea Witch','Witch','Charlatan','Torturer','Wharf','Council Room','Bridge','Magnate','Patrol','Rabble','Smithy','Nobles','Monkey','Corsair','Merchant Ship','Bandit','Artisan','Courtier','Pirate','Bishop','Chapel','Masquerade','Monument','Forge','Expand','Replace','Swindler','Baron','Clerk','Cutpurse','Blockade','Outpost','Militia','Mint','Mine','Trading Post','Remodel','Steward','Salvager','Smugglers','Bureaucrat','Ironworks','Workshop','Vassal','Diplomat','Courtyard','Vault','Library','Island','Moat','Watchtower','Tactician']
TARGET=['Bridge','Witch','Sea Witch','Merchant Ship','Smithy','Monument','Bishop','Conspirator','Swindler','Militia','Courtyard','Fishing Village',WV,'Village','Caravan','Moat','Cellar']
GIVE={'Village':(2,0,0,1),'Smithy':(0,0,0,3),'Militia':(0,2,0,0),'Monument':(0,2,0,0),'Caravan':(1,0,0,1),'Lookout':(1,0,0,0),'Witch':(0,0,0,2),'Moat':(0,0,0,2),'Laboratory':(1,0,0,2),WV:(2,0,1,1),'Fishing Village':(2,1,0,0),'Merchant Ship':(0,2,0,0),'Bishop':(0,1,0,0),'Masquerade':(0,0,0,2),'Baron':(0,0,1,0),'Courtyard':(0,0,0,3),'City':(2,0,0,1),'Grand Market':(1,2,1,1),'Wharf':(0,0,1,2),'Warehouse':(1,0,0,3),'Treasury':(1,1,0,1),'Festival':(2,2,1,0),'Council Room':(0,0,1,4),'Torturer':(0,0,0,3),'Shanty Town':(2,0,0,0),'Lighthouse':(1,1,0,0),'Poacher':(1,1,0,1),'Conspirator':(0,2,0,0),'Bridge':(0,1,1,0),'Upgrade':(1,0,0,1),'Peddler':(1,1,0,1),'Sea Witch':(0,0,0,2),'Salvager':(0,0,1,0),
 'Cellar':(1,0,0,0),'Harbinger':(1,0,0,1),'Merchant':(1,0,0,1),'Sentry':(1,0,0,1),'Vassal':(0,2,0,0),'Diplomat':(0,0,0,2),'Lurker':(1,0,0,0),'Mill':(1,0,0,1),'Mining Village':(2,0,0,1),'Minion':(1,0,0,0),'Patrol':(0,0,0,3),'Secret Passage':(1,0,0,2),'Swindler':(0,2,0,0),'Wishing Well':(1,0,0,1),'Charlatan':(0,3,0,0),'Clerk':(0,2,0,0),'Rabble':(0,0,0,3),'Vault':(0,0,0,2),'Corsair':(0,2,0,0),'Cutpurse':(0,2,0,0),'Haven':(1,0,0,1),'Native Village':(2,0,0,0),'Sailor':(1,0,0,0),'Sea Chart':(1,0,0,1),'Tide Pools':(1,0,0,3)}
class I:
  "A card in play. on: stays next Clean-up for its own sake; kids: what a Throne Room, King's Court or Tiara played with it."
  def __init__(s,c): s.c,s.on,s.kids=c,False,[]
  def stays(s,play): return s.on or any(k in play and k.stays(play) for k in s.kids)
class Game:
  lookev=False   # record a card that was looked at and left on the deck
  def __init__(s,no,seed):
    s.no,s.r=no,random.Random(seed); s.K,s.plan=GAMES[no]; s.N=NAMES[:]; s.r.shuffle(s.N); s.stats=Counter(); s.trash=[]; s.calls=[]; s.buf=[]; s.t=s.x=0; s.hist=[]
    s.sup=Counter({c:12 if V(c) else 10 for c in s.K}); s.sup.update(Copper=85,Silver=80,Gold=60,Platinum=12,Estate=12,Duchy=12,Province=15,Colony=12,Curse=40); s.total=sum(s.sup.values())+50
    new=lambda:{p:[] for p in s.N}; s.D,s.H,s.X,s.P,s.M,s.NV,s.B,s.next,s.lastg=(new() for _ in range(9)); s.monk=[]; s.cors=[]; s.light=set(); s.tok=Counter(); s.turns=Counter(); s.reset(None)
    for p in s.N: s.D[p]=['Copper']*7+['Estate']*3; s.r.shuffle(s.D[p]); s.H[p]=[s.pop(p) for _ in range(5)]
  def reset(s,p): s.a=p; s.ac=s.bu=1; s.co=s.br=s.qr=s.np=s.coll=s.sail=s.merch=0; s.buying=s.greened=s.tiara=s.silver=s.corsd=s.outp=False; s.named=set(); s.mygains=[]
  T=lambda s,c:c in COIN and (c!='Curse' or 'Charlatan' in s.K)
  inplay=lambda s,p:[i.c for i in s.P[p]]
  # --- recording
  def pop(s,p):
    if not s.D[p]: s.D[p],s.X[p]=s.X[p],[]; s.r.shuffle(s.D[p])
    return s.D[p].pop() if s.D[p] else None
  def ev(s,p,a,c,frm=None,to=None,why=None,n=1):
    if n and s.buf and s.buf[-1][:6]==[p,a,c,frm,to,why] and a!='VP_TOKEN' and not(a=='PLAY' and why): s.buf[-1][6]+=n
    elif n: s.buf.append([p,a,c,frm,to,why,n])
  def ctx(s): return {'extra_turn':s.x} if s.x else {}
  def flush(s):
    for p,g in itertools.groupby(s.buf,key=lambda e:e[0]):
      evs=[{k:v for k,v in dict(action_type=a,card_identifier=c,quantity=n,from_zone=f,to_zone=z,cause=w).items() if v is not None} for _,a,c,f,z,w,n in g]
      s.calls.append(['log_ordered_events',dict(player_identifier=p,turn_number=s.t,events=evs,repeat=True,**s.ctx(),**({} if p==s.a else {'active_player':s.a}))])
    s.buf=[]
  # --- moving cards
  def draw(s,p,n,why):
    for _ in range(n):
      c=s.pop(p)
      if c: s.H[p].append(c); s.ev(p,'DRAW',c,None,None,why)
  def disc(s,p,c,why): s.H[p].remove(c); s.X[p].append(c); s.ev(p,'DISCARD',c,'HAND',None,why)
  def tr(s,p,c,why): s.H[p].remove(c); s.trash.append(c); s.ev(p,'TRASH',c,'HAND',None,why)
  def look(s,p,n): return [x for x in (s.pop(p) for _ in range(n)) if x]
  def back(s,p,l,why):
    for x in sorted(l,key=s.worth): s.D[p].append(x); s.ev(p,'TOPDECK',x,'DECK','DECK_TOP',why)
  def away(s,p,x,act,why): (s.trash if act=='TRASH' else s.X[p]).append(x); s.ev(p,act,x,'DECK',None,why)
  def tokens(s,p,n,c): s.tok[p]+=n; s.ev(p,'VP_TOKEN',c,None,None,c,n)
  def gain(s,p,c,why,to=None,act='GAIN',frm='SUPPLY'):
    if frm=='SUPPLY':
      if s.sup[c]<=0: return False
      s.sup[c]-=1
    else: s.trash.remove(c)
    z={'HAND':s.H,'DECK_TOP':s.D,None:s.X}.get(to)
    if to=='SET_ASIDE': s.B[p].append(['Blockade',c])
    else: z[p].append(c)
    s.ev(p,act,c,frm,to,why); s.stats[f'{act} {c}']+=1
    if p==s.a:
      s.mygains.append(c)
      if s.buying and V(c): s.greened=True
      if s.coll and A(c):
        for _ in range(s.coll): s.tokens(p,1,'Collection'); s.stats['Collection token']+=1
      for o,x,safe in list(s.block):
        if o!=p and x==c and p not in safe: s.stats['Blockade curse']+=1; s.gain(p,'Curse','Blockade')
    if to is None and c in s.X[p]:
      if 'Watchtower' in s.H[p] and c in('Curse','Copper'): s.X[p].remove(c); s.trash.append(c); s.ev(p,'TRASH',c,'DISCARD',None,'Watchtower'); s.stats['Watchtower trash']+=1
      elif p==s.a and s.sail and c in DUR and A(c) and s.useful(p,c,False): s.sail-=1; s.X[p].remove(c); s.stats['Sailor plays']+=1; s.put(p,c,'DISCARD','Sailor')
      elif not(V(c) and not A(c) and not s.T(c)) and c not in('Curse','Copper'):
        w='Tiara' if p==s.a and s.tiara else 'Watchtower' if 'Watchtower' in s.H[p] else None
        if w: s.X[p].remove(c); s.D[p].append(c); s.ev(p,'TOPDECK',c,'DISCARD','DECK_TOP',w); s.stats[w+' topdeck']+=1
    if c=='Mint':
      for i in [i for i in s.P[p] if s.T(i.c) and i.c not in DUR]: s.P[p].remove(i); s.trash.append(i.c); s.ev(p,'TRASH',i.c,'IN_PLAY',None,'Mint'); s.stats['Mint trash']+=1
    if act=='BUY' and V(c):
      for _ in range(s.inplay(p).count('Hoard')): s.gain(p,'Gold','Hoard'); s.stats['Hoard gold']+=1
    for o in list(s.monk):
      if s.N[s.N.index(o)-1]==p: s.draw(o,1,'Monkey'); s.stats['Monkey draw']+=1
    if s.T(c) and 'Pirate' in s.K:
      for o in s.N:
        if 'Pirate' in s.H[o]: s.H[o].remove('Pirate'); s.stats['Pirate reaction']+=1; s.put(o,'Pirate','HAND')
    return True
  block=property(lambda s:[(o,b[1],b[2]) for o in s.N for b in s.B[o] if b[0]=='Blockade' and len(b)>2])
  # --- choices
  def cost(s,c):
    k=base(c)-s.br-(s.qr if A(c) else 0)
    if c=='Peddler' and s.buying: k-=2*sum(A(x) for x in s.inplay(s.a))
    return max(0,k)
  def opts(s,f): return sorted(c for c,q in s.sup.items() if q>0 and f(c))
  def same(s,x,k): return s.opts(lambda z:s.cost(z)==k)
  def empty(s): return sum(q==0 for q in s.sup.values())
  def over(s): return not s.sup['Province'] or not s.sup['Colony'] or s.empty()>=4
  def others(s): i=s.N.index(s.a); return s.N[i+1:]+s.N[:i]
  def hit(s,c):
    out=[]
    for o in s.others():
      if 'Diplomat' in s.H[o] and len(s.H[o])>=5:
        s.ev(o,'REVEAL','Diplomat','HAND',None,'Diplomat'); s.draw(o,2,'Diplomat'); s.stats['Diplomat reaction']+=1
        for _ in range(3): s.disc(o,s.least(s.H[o],True),'Diplomat')
      if o in s.light: s.stats['Lighthouse block']+=1
      elif 'Moat' in s.H[o]: s.ev(o,'REVEAL','Moat','HAND',None,'Moat'); s.stats['Moat block']+=1
      else: out.append(o)
    return out
  def late(s): return s.sup['Colony']<=5 or s.sup['Province']<=5 or s.t>=17 or s.empty()>=3
  def own(s,p): return Counter(s.D[p]+s.H[p]+s.X[p]+s.inplay(p)+s.M[p]+s.NV[p]+[b[1] for b in s.B[p]])
  green=lambda s,c:V(c) and not A(c) and not s.T(c)
  def worth(s,c):
    if c=='Curse': return -2
    if c=='Duke' or c=='Gardens': return 2
    if s.green(c): return (-1 if c=='Estate' else 0) if not s.late() else base(c)*2-3
    return {'Copper':1,'Moat':2.5}.get(c,base(c)+1)
  def junk(s,p,c):
    if c=='Curse': return True
    if any(x=='Gardens' for x,_ in s.plan[p]): return False
    if c=='Estate': return not s.late()
    return c=='Copper' and not s.late() and sum(COIN[x]*n for x,n in s.own(p).items() if s.T(x))>8
  def least(s,l,keep=False): return min(sorted(l),key=lambda c:(0 if keep and (c=='Curse' or s.green(c)) else 1,s.worth(c)))
  def est(s,p): return s.co+sum(COIN[c] for c in s.H[p] if s.T(c))+3*s.H[p].count('Bank')
  def forge(s,p):
    H=s.H[p]; best=(1,None,None)
    for n in range(1,len(H)+1):
      for ix in itertools.combinations(range(len(H)),n):
        l=[H[i] for i in ix]; k=sum(s.cost(x) for x in l); lost=sum(3*(-1) if s.junk(p,x) else s.worth(x)*1.3 for x in l)
        for g in s.opts(lambda z:s.cost(z)==k and z!='Curse'):
          v={'Colony':26,'Province':12,'Platinum':14}.get(g,s.worth(g) if g not in('Estate','Copper') else 0)-lost
          if v>best[0]: best=(v,l,g)
    return best
  def useful(s,p,c,held=True):
    H=s.H[p][:]
    if held: H.remove(c)
    j=sum(s.junk(p,x) for x in H); acts=[x for x in H if A(x) and x not in MULTI]
    if c in MULTI: return any(x in TARGET or x in FIRST or s.useful(p,x) for x in acts if x not in('Lookout','Chapel'))
    if c=='Chapel': return j>0
    if c=='Trading Post': return j>=2
    if c in('Remodel','Expand','Salvager','Bishop','Upgrade','Replace'): return bool(H) and (j>0 or c=='Upgrade' and any(base(x)<5 for x in H) or c in('Remodel','Expand','Replace') and any(base(x)>=6 for x in H) or c=='Bishop')
    if c=='Lookout': return s.t<13
    if c=='Watchtower': return len(H)<5
    if c=='Library': return len(H)<7
    if c=='Baron': return 'Estate' in H or s.late()
    if c=='Cellar': return any(s.least(H,True)==x and (s.green(x) or x in('Curse','Copper')) for x in H)
    if c=='Mine': return any(x in('Copper','Silver','Gold') for x in H)
    if c=='Mint': return any(s.T(x) and base(x)>=3 for x in H)
    if c=='Treasure Map': return c in H
    if c=='Forge': return s.forge(p)[1] is not None
    if c=='Tactician': return bool(H) and s.est(p)<8
    if c=='Outpost': return not s.x and not s.outp
    if c=='Smugglers': return bool(s.smug())
    if c=='Tide Pools': return True
    return True
  def smug(s): q=s.N[s.N.index(s.a)-1]; return [c for c in set(s.lastg[q]) if s.sup[c]>0 and s.cost(c)<=6 and c not in('Copper','Curse','Estate')]
  def act(s,p):
    H=s.H[p]; h={c for c in H if A(c) and s.useful(p,c)}; m=next((c for c in(KC,'Throne Room') if c in h),None)
    if m:
      good=[c for c in H if A(c) and c not in MULTI and c not in('Lookout','Chapel')]
      if H.count(m)>1 and len(good)>=2 or len(good)==1 or not any(c in FIRST for c in good) or s.ac==1 and any(c in TARGET for c in good): return m
      h-=set(MULTI)
      if len(good)==1: return m
    for c in FIRST:
      if c in h: return c
    if s.np>=2 and 'Conspirator' in h: return 'Conspirator'
    if 'Nobles' in h and s.ac==1 and sum(c in LAST for c in H)>2: return 'Nobles'
    return next((c for c in LAST if c in h),None)
  def target(s,p,m):
    H=s.H[p]; good=[c for c in H if A(c) and c not in MULTI and c not in('Lookout','Chapel') and s.useful(p,c)]
    if m in H and len(good)>=2: return m
    return min(sorted(good),key=lambda c:TARGET.index(c) if c in TARGET else 50+(FIRST+LAST).index(c)) if good else None
  def want(s,p,o):
    n=s.own(p); late=s.late(); inp=s.inplay(p)
    if 'Mint' in o and any(s.T(c) and base(c)>=3 for c in inp): o=[c for c in o if c!='Mint']
    if 'Colony' in o: return 'Colony'
    if 'Platinum' in o and not(late and 'Province' in o): return 'Platinum'
    if 'Province' in o and (late or s.t>10): return 'Province'
    good=[c for c,k in s.plan[p] if c in o and n[c]<k]
    if late and 'Gardens' in good: return 'Gardens'
    if late and s.sup['Colony']+s.sup['Province']<=9 and 'Duchy' in o: return 'Duchy'
    rich=[c for c in good if s.cost(c)>=5 or base(c)>=6]
    if rich: return rich[0]
    if 'Gold' in o: return 'Gold'
    if good: return good[0]
    if 'Silver' in o and n['Silver']<5+(s.t>8)*3: return 'Silver'
    if late and s.sup['Colony']<=2 and 'Estate' in o: return 'Estate'
  def pickgain(s,p,o):
    if not o: return None
    return s.want(p,o) or max(o,key=lambda c:(s.worth(c),c))
  upto=lambda s,k:s.opts(lambda z:s.cost(z)<=k and z not in('Curse','Copper'))
  # --- playing
  def put(s,p,c,frm,why=None):
    "The card has already left its old place."
    i=I(c); s.P[p].append(i); s.ev(p,'PLAY',c,frm,None,why); s.stats['play '+c]+=1
    if p!=s.a: i.on=True; s.ev(p,'STAY_IN_PLAY',c)
    s.do(p,i); return i
  def play(s,p,c): s.H[p].remove(c); s.ac-=1; s.put(p,c,'HAND')
  def again(s,p,i,m): s.ev(p,'PLAY',i.c,'IN_PLAY',None,m); s.stats['play '+i.c]+=1; s.do(p,i)
  def multi(s,p,i):
    m=i.c; n=MULTI[m]; x=s.target(p,m)
    if not x: s.stats[m+' wasted']+=1; return
    s.H[p].remove(x); k=s.put(p,x,'HAND',m); i.kids.append(k)
    for _ in range(n-1): s.again(p,k,m)
    s.stats[f'x{n} {x}']+=1; s.hist.append((s.t,p,m,x,n))
  def do(s,p,i):
    c=i.c
    if s.T(c) and not A(c): return s.treasure(p,i)
    if p==s.a: s.np+=1
    if c in MULTI: return s.multi(p,i)
    H=s.H[p]; d=lambda n:s.draw(p,n,c); a,co,b,n=GIVE.get(c,(0,0,0,0)); s.ac+=a; s.co+=co; s.bu+=b
    if c!='Vault' or 1: d(n)
    later=lambda f,*z:(s.next[p].append((c,f,z)),setattr(i,'on',True))
    foes=s.hit(c) if ATT(c) else []
    if c in('Witch','Sea Witch','Charlatan'):
      for o in foes: s.gain(o,'Curse',c)
      if c=='Sea Witch': later('seawitch')
    elif c=='Militia':
      for o in foes:
        while len(s.H[o])>3: s.disc(o,s.least(s.H[o],True),c)
    elif c=='Torturer':
      for o in foes:
        h=s.H[o]; bad=sum(x=='Curse' or s.green(x) for x in h)
        if bad>=2 or not h or len(h)>=2 and s.r.random()<.5:
          for _ in range(min(2,len(h))): s.disc(o,s.least(h,True),c)
        else: s.gain(o,'Curse',c,'HAND')
    elif c=='Steward':
      j=[x for x in H if s.junk(p,x)]
      if len(j)>=2:
        for x in sorted(j,key=s.worth)[:2]: s.tr(p,x,c)
      elif s.ac: d(2)
      else: s.co+=2
    elif c=='Nobles':
      if s.ac==0 and any(A(x) and x!='Nobles' and s.useful(p,x) for x in H): s.ac+=2
      else: d(3)
    elif c=='Monument': s.tokens(p,1,c)
    elif c=='Island':
      if i in s.P[p]: s.P[p].remove(i); s.M[p].append(c); s.ev(p,'SET_ASIDE',c,'IN_PLAY',None,c)
      if H: x=min(sorted(H),key=lambda x:(not s.green(x),x!='Curse',s.worth(x))); H.remove(x); s.M[p].append(x); s.ev(p,'SET_ASIDE',x,'HAND',None,c)
    elif c=='Lookout':
      top=s.look(p,3)
      if top: x=s.least(top); top.remove(x); s.away(p,x,'TRASH',c)
      if top: x=s.least(top,True); top.remove(x); s.away(p,x,'DISCARD',c)
      s.back(p,top,c)
    elif c=='Trading Post':
      k=min(2,len(H))
      for _ in range(k): s.tr(p,s.least(H),c)
      if k==2: s.gain(p,'Silver',c,'HAND')
    elif c=='Bishop':
      n=1
      if H: x=s.least(H); n+=s.cost(x)//2; s.tr(p,x,c)
      s.tokens(p,n,c)
      for o in s.others():
        j=[x for x in s.H[o] if s.junk(o,x)]
        if j: s.tr(o,s.least(j),c)
    elif c=='Watchtower': d(max(0,6-len(H)))
    elif c=='Library': d(max(0,7-len(H)))
    elif c=='Masquerade':
      s.flush(); give={q:(s.least(s.H[q]) if s.H[q] else None) for q in s.N}; w=[q for q in s.N if give[q]]
      if len(w)>1:
        for q in w: s.H[q].remove(give[q])
        for k,q in enumerate(w): s.H[w[(k+1)%len(w)]].append(give[q])
        s.calls.append(['log_masquerade',dict(active_player=p,turn_number=s.t,passes=give,repeat=True,**s.ctx())])
      j=[x for x in H if s.junk(p,x)]
      if j: s.tr(p,s.least(j),c)
    elif c=='Baron':
      if 'Estate' in H: s.disc(p,'Estate',c); s.co+=4
      else: s.gain(p,'Estate',c)
    elif c=='Courtyard':
      if H:
        t=[x for x in H if A(x)] if not s.ac else []; x=max(sorted(t),key=s.worth) if t else s.least(H); H.remove(x); s.D[p].append(x); s.ev(p,'TOPDECK',x,'HAND','DECK_TOP',c)
    elif c=='City':
      if s.empty()>=1: d(1); s.stats['City level 2']+=1
      if s.empty()>=2: s.bu+=1; s.co+=1; s.stats['City level 3']+=1
    elif c=='Warehouse':
      for _ in range(min(3,len(H))): s.disc(p,s.least(H,True),c)
    elif c=='Council Room':
      for o in s.others(): s.draw(o,1,c)
    elif c in('Remodel','Expand','Upgrade','Replace'):
      if H:
        up={'Remodel':2,'Expand':3,'Upgrade':1,'Replace':2}[c]; big=[x for x in H if x!='Colony' and not(x=='Province' and up<3) and base(x)>=6 and base(x)+up>=(9 if not s.late() else 8) and c!='Upgrade']; j=[x for x in H if s.junk(p,x)]
        x=max(big,key=base) if big and (s.late() or not j) else s.least(j or H); k=s.cost(x); s.tr(p,x,c)
        y=s.pickgain(p,s.opts(lambda z:(s.cost(z)==k+1 if c=='Upgrade' else s.cost(z)<=k+up) and z!='Curse'))
        if y:
          s.gain(p,y,c,'DECK_TOP' if c=='Replace' and (A(y) or s.T(y)) else None)
          if c=='Replace' and V(y):
            for o in foes: s.gain(o,'Curse',c)
    elif c=='Shanty Town':
      for x in H: s.ev(p,'REVEAL',x,'HAND',None,c)
      if not any(A(x) for x in H): d(2)
    elif c=='Magnate':
      for x in H: s.ev(p,'REVEAL',x,'HAND',None,c)
      d(sum(s.T(x) for x in H))
    elif c=='Chapel':
      for x in sorted([x for x in H if s.junk(p,x)],key=s.worth)[:4]:
        if s.junk(p,x): s.tr(p,x,c)
    elif c=='Poacher':
      for _ in range(min(s.empty(),len(H))): s.disc(p,s.least(H,True),c)
    elif c=='Conspirator':
      if s.np>=3: d(1); s.ac+=1; s.stats['Conspirator chain']+=1
    elif c=='Bridge': s.br+=1
    elif c=='Salvager':
      if H: x=max(H,key=base) if s.late() and max(map(base,H))==9 else s.least(H); s.co+=s.cost(x); s.tr(p,x,c)
    elif c=='Artisan':
      y=s.pickgain(p,s.upto(5))
      if y: s.gain(p,y,c,'HAND')
      if H: t=[x for x in H if A(x)] if not s.ac else []; x=max(sorted(t),key=s.worth) if t else s.least(H); H.remove(x); s.D[p].append(x); s.ev(p,'TOPDECK',x,'HAND','DECK_TOP',c)
    elif c=='Bandit':
      s.gain(p,'Gold',c)
      for o in foes:
        top=s.look(o,2)
        for x in top: s.ev(o,'REVEAL',x,'DECK',None,c)
        t=[x for x in top if s.T(x) and x!='Copper']
        if t: x=s.least(t); top.remove(x); s.away(o,x,'TRASH',c); s.stats['Bandit trash']+=1
        for x in top: s.away(o,x,'DISCARD',c)
    elif c=='Bureaucrat':
      s.gain(p,'Silver',c,'DECK_TOP')
      for o in foes:
        v=[x for x in s.H[o] if V(x)]
        if v: x=s.least(v); s.H[o].remove(x); s.D[o].append(x); s.ev(o,'TOPDECK',x,'HAND','DECK_TOP',c); s.stats['Bureaucrat hit']+=1
        else:
          for x in s.H[o]: s.ev(o,'REVEAL',x,'HAND',None,c)
    elif c=='Cellar':
      l=[x for x in H if s.green(x) or x in('Curse','Copper')]
      for x in l: s.disc(p,x,c)
      d(len(l))
    elif c=='Harbinger':
      l=[x for x in s.X[p] if not s.green(x) and x not in('Curse','Copper')]
      if l: x=max(sorted(l),key=s.worth); s.X[p].remove(x); s.D[p].append(x); s.ev(p,'TOPDECK',x,'DISCARD','DECK_TOP',c)
    elif c=='Merchant': s.merch+=1
    elif c=='Mine':
      t=[x for x in('Gold','Silver','Copper') if x in H]
      if t:
        x=t[0]; k=s.cost(x); s.tr(p,x,c); o=s.opts(lambda z:s.T(z) and z!='Curse' and s.cost(z)<=k+3)
        if o: s.gain(p,max(o,key=lambda z:(COIN[z],base(z))),c,'HAND')
    elif c=='Sentry':
      keep=[]
      for x in s.look(p,2):
        if s.junk(p,x): s.away(p,x,'TRASH',c); s.stats['Sentry trash']+=1
        elif s.green(x) or x=='Copper': s.away(p,x,'DISCARD',c)
        else: keep.append(x)
      s.back(p,keep,c)
    elif c=='Vassal':
      for x in s.look(p,1):
        s.away(p,x,'DISCARD',c)
        if A(x) and s.useful(p,x,False): s.X[p].remove(x); s.stats['Vassal plays']+=1; s.put(p,x,'DISCARD',c)
    elif c in('Workshop','Ironworks'):
      y=s.pickgain(p,s.upto(4))
      if y:
        s.gain(p,y,c)
        if c=='Ironworks': s.ac+=A(y); s.co+=s.T(y); d(int(V(y)))
    elif c=='Courtier':
      if H:
        ty=lambda x:sum(map(bool,(A(x),s.T(x),V(x),ATT(x),CARDS[x]['re'],x in DUR,x=='Curse' and not s.T(x)))); x=max(sorted(H),key=ty); s.ev(p,'REVEAL',x,'HAND',None,c); s.stats[f'Courtier {ty(x)} types']+=1
        for z in ([('c'),('g'),('b'),('a')] if s.ac or not any(A(y) for y in H) else ['a','c','g','b'])[:ty(x)]:
          if z=='a': s.ac+=1
          if z=='b': s.bu+=1
          if z=='c': s.co+=3
          if z=='g': s.gain(p,'Gold',c)
    elif c=='Diplomat':
      if len(H)<=5: s.ac+=2; s.stats['Diplomat actions']+=1
    elif c=='Lurker':
      t=[x for x in s.trash if A(x) and base(x)>=5]
      if t: s.gain(p,max(sorted(t),key=s.worth),c,None,'GAIN','TRASH'); s.stats['Lurker gain']+=1
      else:
        o=s.opts(A)
        if o: x=max(o,key=base) if 'Lurker' in H else min(o,key=base); s.sup[x]-=1; s.trash.append(x); s.ev(p,'TRASH',x,'SUPPLY',None,c)
    elif c=='Mill':
      j=[x for x in H if s.green(x) or x=='Curse']
      if len(j)>=2:
        for x in j[:2]: s.disc(p,x,c)
        s.co+=2
    elif c=='Mining Village':
      e=s.est(p)
      if i in s.P[p] and any(e<k<=e+2 for k in(9,11)): s.P[p].remove(i); s.trash.append(c); s.ev(p,'TRASH',c,'IN_PLAY',None,c); s.co+=2; s.stats['Mining Village trash']+=1
    elif c=='Minion':
      if 'Minion' in H or s.est(p)>=5: s.co+=2
      else:
        for q in [p]+[o for o in foes if len(s.H[o])>=5]:
          for x in s.H[q][:]: s.disc(q,x,c)
          s.draw(q,4,c)
        s.stats['Minion new hand']+=1
    elif c=='Patrol':
      keep=[]
      for x in s.look(p,4):
        if V(x) or x=='Curse': H.append(x); s.ev(p,'REVEAL',x,'DECK','HAND',c)
        else: keep.append(x); s.ev(p,'REVEAL',x,'DECK',None,c)
      s.back(p,keep,c)
    elif c=='Secret Passage':
      if H:
        x=s.least(H,True); H.remove(x)
        if s.green(x) or x in('Curse','Copper'): s.D[p].insert(0,x); z='DECK_BOTTOM'
        else: s.D[p].append(x); z='DECK_TOP'
        s.ev(p,'TOPDECK',x,'HAND',z,c)
    elif c=='Swindler':
      for o in foes:
        for x in s.look(o,1):
          k=s.cost(x); s.away(o,x,'TRASH',c); l=s.same(x,k)
          if l: s.gain(o,min(l,key=s.worth),c)
    elif c=='Wishing Well':
      if s.D[p]:
        g=Counter(s.D[p]).most_common(1)[0][0]; x=s.pop(p); ok=x==g; (H if ok else s.D[p]).append(x); s.ev(p,'REVEAL',x,'DECK','HAND' if ok else 'DECK_TOP',c); s.stats['Wishing Well hit']+=ok
    elif c=='Clerk':
      for o in foes:
        if len(s.H[o])>=5: x=s.least(s.H[o]); s.H[o].remove(x); s.D[o].append(x); s.ev(o,'TOPDECK',x,'HAND','DECK_TOP',c)
    elif c=='Forge':
      _,l,g=s.forge(p)
      for x in l or []: s.tr(p,x,c)
      if g: s.gain(p,g,c); s.stats['Forge big']+=base(g)>=8
      elif s.sup['Copper']: s.gain(p,'Copper',c)   # trashing nothing totals 0
    elif c=='Mint':
      t=[x for x in H if s.T(x) and s.sup[x]]
      if t: x=max(sorted(t),key=base); s.ev(p,'REVEAL',x,'HAND',None,c); s.gain(p,x,c)
    elif c=='Rabble':
      for o in foes:
        keep=[]
        for x in s.look(o,3):
          s.ev(o,'REVEAL',x,'DECK',None,c)
          if A(x) or s.T(x): s.away(o,x,'DISCARD',c)
          else: keep.append(x)
        s.back(o,keep,c)
    elif c=='Vault':
      for x in [x for x in H if not s.T(x) and not(A(x) and s.ac)]: s.disc(p,x,c); s.co+=1
      for o in s.others():
        j=[x for x in s.H[o] if s.green(x) or x=='Curse']
        if len(j)>=2:
          for x in j[:2]: s.disc(o,x,c)
          s.draw(o,1,c); s.stats['Vault swap']+=1
    elif c=='Blockade':
      y=s.pickgain(p,s.upto(4))
      if y: s.gain(p,y,c,'SET_ASIDE'); b=next((b for b in s.B[p][::-1] if b[:2]==['Blockade',y] and len(b)==2),None)
      if y and b: b.append(set(s.others())-set(foes)); later('fetch',b)
    elif c=='Corsair': later('draw',1); s.cors.append((p,set(foes)))
    elif c=='Cutpurse':
      for o in foes:
        if 'Copper' in s.H[o]: s.disc(o,'Copper',c)
        else:
          for x in s.H[o]: s.ev(o,'REVEAL',x,'HAND',None,c)
    elif c=='Haven':
      if H: t=[x for x in H if A(x)] if not s.ac else []; x=max(sorted(t),key=s.worth) if t else s.least(H); H.remove(x); b=[c,x]; s.B[p].append(b); s.ev(p,'SET_ASIDE',x,'HAND',None,c); later('fetch',b)
    elif c=='Monkey': later('draw',1); s.monk.append(p)
    elif c=='Native Village':
      if len(s.NV[p])>=3:
        for x in s.NV[p]: H.append(x); s.ev(p,'DRAW',x,'SET_ASIDE',None,c)
        s.NV[p]=[]; s.stats['Native Village fetch']+=1
      else:
        for x in s.look(p,1): s.NV[p].append(x); s.ev(p,'SET_ASIDE',x,'DECK',None,c)
    elif c=='Outpost':
      if not s.outp and not s.x: s.outp=True; i.on=True
    elif c=='Pirate': later('pirate')
    elif c=='Sailor': s.sail+=1; later('sailor')
    elif c=='Sea Chart':
      for x in s.look(p,1):
        ok=x in s.inplay(p); (H if ok else s.D[p]).append(x); s.ev(p,'REVEAL',x,'DECK','HAND' if ok else 'DECK_TOP',c); s.stats['Sea Chart hit']+=ok
    elif c=='Smugglers':
      l=s.smug()
      if l: s.gain(p,max(sorted(l),key=s.worth),c)
    elif c=='Tactician':
      if H:
        for x in H[:]: s.disc(p,x,c)
        later('tact'); s.stats['Tactician discards']+=1
    elif c=='Tide Pools': later('tide')
    elif c=='Treasure Map':
      a=i in s.P[p]
      if a: s.P[p].remove(i); s.trash.append(c); s.ev(p,'TRASH',c,'IN_PLAY',None,c)
      if c in H:
        s.tr(p,c,c)
        if a:
          for _ in range(4): s.gain(p,'Gold',c,'DECK_TOP')
          s.stats['Treasure Map gold']+=1
    elif c=='Caravan': later('draw',1)
    elif c=='Wharf': later('wharf')
    elif c=='Fishing Village': later('fish')
    elif c=='Merchant Ship': later('coin',2)
    elif c=='Lighthouse': later('coin',1); s.light.add(p)
    elif c not in GIVE: raise SystemExit('no rule: '+c)
  def treasure(s,p,i):
    c=i.c; H=s.H[p]; s.co+=COIN[c]
    if c=='Bank': n=sum(s.T(x) for x in s.inplay(p)); s.co+=n; s.stats['Bank best']=max(s.stats['Bank best'],n)
    elif c=='Curse': s.stats['Curse played']+=1
    elif c=='Silver' and not s.silver: s.silver=True; s.co+=s.merch
    elif c=='Astrolabe': s.bu+=1; s.next[p].append((c,'astro',())); i.on=True
    elif c=='Quarry': s.qr+=2
    elif c=='Collection': s.bu+=1; s.coll+=1
    elif c=='Tiara':
      s.bu+=1; s.tiara=True; l=[x for x in H if s.T(x)]
      if l:
        x='Tiara' if 'Tiara' in l and len(l)>2 else 'Bank' if 'Bank' in l else max(sorted(l),key=lambda x:COIN[x]); H.remove(x); k=s.put(p,x,'HAND',c); i.kids.append(k); s.again(p,k,c); s.stats['x2 '+x]+=1; s.hist.append((s.t,p,c,x,2))
    elif c=='Anvil':
      if 'Copper' in H:
        y=s.want(p,s.upto(4))
        if y and s.est(p)<9: s.disc(p,'Copper',c); s.gain(p,y,c); s.stats['Anvil gain']+=1
    elif c=='War Chest':
      o=[x for x in s.upto(5)]; q=s.others()[0]
      if o: s.named.add(s.pickgain(p,[x for x in o if x not in s.named] or o)); o=[x for x in o if x not in s.named]; y=s.pickgain(p,o); y and s.gain(p,y,c)
    elif c=='Crystal Ball':
      s.bu+=1
      for x in s.look(p,1):
        if s.junk(p,x): s.away(p,x,'TRASH',c)
        elif s.T(x) or A(x) and s.useful(p,x,False): s.stats['Crystal Ball plays']+=1; s.put(p,x,'DECK',c)
        elif s.green(x) or x=='Curse': s.away(p,x,'DISCARD',c)
        else: s.D[p].append(x); s.lookev and s.ev(p,'REVEAL',x,'DECK','DECK_TOP',c)
    elif c=='Investment':
      if H: s.tr(p,s.least(H),c)
      k={x for x in H if s.T(x)}
      if len(k)>=2 and i in s.P[p]:
        s.P[p].remove(i); s.trash.append(c); s.ev(p,'TRASH',c,'IN_PLAY',None,c)
        for x in H: s.ev(p,'REVEAL',x,'HAND',None,c)
        s.tokens(p,len(k),c); s.stats['Investment tokens']+=len(k)
      else: s.co+=1
    if c in('Silver','Gold') and not s.corsd and p==s.a and i in s.P[p] and any(o!=p and p in hit for o,hit in s.cors): s.corsd=True; s.P[p].remove(i); s.trash.append(c); s.ev(p,'TRASH',c,'IN_PLAY',None,'Corsair'); s.stats['Corsair trash']+=1
  def start(s,p):
    s.monk=[o for o in s.monk if o!=p]; s.cors=[z for z in s.cors if z[0]!=p]; s.light.discard(p); jobs,s.next[p]=s.next[p],[]
    for i in s.P[p]: i.on=False
    H=s.H[p]
    for c,f,z in jobs:
      if f=='draw': s.draw(p,z[0],c)
      elif f=='coin': s.co+=z[0]
      elif f=='wharf': s.draw(p,2,c); s.bu+=1
      elif f=='fish': s.ac+=1; s.co+=1
      elif f=='astro': s.co+=1; s.bu+=1
      elif f=='tact': s.draw(p,5,c); s.ac+=1; s.bu+=1
      elif f in('seawitch','tide'):
        if f=='seawitch': s.draw(p,2,c)
        for _ in range(min(2,len(H))): s.disc(p,s.least(H,True),c)
      elif f=='fetch': s.B[p]=[b for b in s.B[p] if b is not z[0]]; H.append(z[0][1]); s.ev(p,'DRAW',z[0][1],'SET_ASIDE',None,c)
      elif f=='pirate': o=s.opts(lambda x:s.T(x) and x!='Curse' and s.cost(x)<=6); s.gain(p,max(o,key=lambda x:(COIN[x],base(x))),c,'HAND')
      elif f=='sailor':
        s.co+=2; j=[x for x in H if s.junk(p,x)]
        if j: s.tr(p,s.least(j),c)
    while 'Clerk' in H: H.remove('Clerk'); s.stats['Clerk at start']+=1; s.put(p,'Clerk','HAND')
  def treasures(s,p):
    H=s.H[p]; skip=False
    if 'Grand Market' in s.K and any(c=='Grand Market' and s.own(p)[c]<k for c,k in s.plan[p]) and s.sup['Grand Market']: e=s.est(p); skip=6<=e-H.count('Copper') and e<9
    pri=['Anvil','Investment','Quarry','Crystal Ball','War Chest','Collection','Astrolabe']
    while True:
      l=[c for c in H if s.T(c) and not(c=='Copper' and skip) and not(c=='Investment' and not any(s.junk(p,x) for x in H))]
      if not l: break
      f=[c for c in pri if c in l]; rest=[c for c in l if c not in('Tiara','Bank')]
      if f: c=f[0]
      elif 'Tiara' in l and (l.count('Tiara')>1 or 'Bank' not in l or not rest): c='Tiara'
      elif rest: c=max(sorted(rest),key=lambda c:COIN[c])
      else: c=l[0]
      H.remove(c); s.put(p,c,'HAND')
  def turn(s,p,x=0):
    s.reset(p); s.x=x; H=s.H[p]; s.turns[p]+=not x
    if H: s.calls.append(['log_starting_hand',dict(player_identifier=p,turn_number=s.t,hand=dict(Counter(H)),**s.ctx())])
    s.start(p)
    while s.ac and (c:=s.act(p)): s.play(p,c)
    s.buying=True; s.treasures(p); s.best=max(getattr(s,'best',(0,)),(s.co,s.t,p))
    while s.bu:
      o=s.opts(lambda c:s.cost(c)<=s.co and not(c=='Grand Market' and 'Copper' in s.inplay(p)) and c not in('Curse','Copper')); c=s.want(p,o)
      if not c: break
      s.stats['Peddler cheap']+=c=='Peddler' and s.cost(c)<=4; s.bu-=1; s.co-=s.cost(c); s.gain(p,c,None,None,'BUY')
    if not s.greened:
      for i in [i for i in s.P[p] if i.c=='Treasury']: s.P[p].remove(i); s.D[p].append('Treasury'); s.ev(p,'TOPDECK','Treasury','IN_PLAY','DECK_TOP','Treasury')
    s.buying=False
    for c,n in Counter(H).items(): s.ev(p,'CLEANUP',c,'HAND',None,None,n)
    stay=[i for i in s.P[p] if i.stays(s.P[p])]
    for c,n in Counter(i.c for i in stay).items(): s.ev(p,'STAY_IN_PLAY',c,None,None,None,n); s.stats['stayed '+c]+=c in MULTI or c=='Tiara'
    s.X[p]+=H[:]+[i.c for i in s.P[p] if i not in stay]; H.clear(); s.P[p]=stay; s.lastg[p]=s.mygains
    s.flush(); extra=s.outp; s.br=s.qr=0; H+=[c for c in (s.pop(p) for _ in range(3 if extra else 5)) if c]
    assert sum(s.sup.values())+len(s.trash)+sum(sum(s.own(q).values()) for q in s.N)==s.total and min(s.sup.values())>=0
    return extra
  def run(s):
    for s.t in range(1,41):
      for p in s.N:
        e=s.turn(p)
        if s.over(): return s.done(p)
        if e:
          s.stats['Outpost turn']+=1; s.turn(p,1)
          if s.over(): return s.done(p)
    return None
  def done(s,p):
    s.last=p; s.decks={q:dict(s.own(q)) for q in s.N}
    s.vp={q:sum(VP.get(c,0)*n for c,n in d.items())+s.tok[q]+d.get('Gardens',0)*(sum(d.values())//10)+d.get('Duke',0)*d.get('Duchy',0) for q,d in s.decks.items()}
    s.stats['Duke scored']=sum(d.get('Duke',0)*d.get('Duchy',0) for d in s.decks.values())
    key={q:(-s.vp[q],s.turns[q]) for q in s.N}; s.pl={q:1+sum(key[o]<key[q] for o in s.N) for q in s.N}; win=[q for q in s.N if s.pl[q]==1]; s.win=win[0] if len(win)==1 else None
    return s
def export(g,seed):
  note=f"SIMULATED game: played out by a script with computer-chosen strategies (ten.py game {g.no+1}, seed {seed}); not observed real play."
  return dict(start=dict(player_names=g.N,uses_platinum_colony=True,expansion_set='Base 2E + Intrigue 2E + Prosperity 2E + Seaside 2E',notes=note),kingdom=g.K,calls=g.calls,finish=dict(winner_identifier=g.win,final_scores=g.vp,placements=g.pl,final_decks=g.decks),turns=dict(g.turns),seed=seed,hist=g.hist,stats=dict(g.stats),best=g.best)
def search(i,tries=400):
  best=None; ends=Counter(); wins=Counter(); miss=Counter()
  for sd in range(20261227+1000*i,20261227+1000*i+tries):
    g=Game(i,sd).run()
    if not g: ends['none']+=1; continue
    ends[g.t]+=1; wins[g.win]+=1; un=[c for c in g.K if not g.stats['play '+c] and not(c in('Gardens','Duke') and any(c in d for d in g.decks.values()))]+[n for n in NEED[i] if not g.stats[n]]; miss.update(un)
    k=(len(un),abs(g.t-20))
    if best is None or k<best[0]: best=(k,sd,un)
  return i,best,dict(ends),dict(wins),dict(miss)
