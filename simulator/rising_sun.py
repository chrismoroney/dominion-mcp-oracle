"""Rising Sun: Omens, Prophecies, Shadow cards, Debt and Events."""
import json,random,sys; from collections import Counter,defaultdict; from concurrent.futures import ProcessPoolExecutor
import engine,players; from players import *
RSC=json.load(open(S+'/cards_rising_sun.json')); CARDS=engine.CARDS; CARDS.update({n:dict(d) for n,d in RSC.items()}); NAMES=['P001','P005','P003','P002','P004']; engine.NAMES=players.NAMES=NAMES
OMENS={'Kitsune','Mountain Shrine','Poet','River Shrine','Rustic Village','Tea House'}; SHADOW={'Alley','Fishmonger','Ninja','Ronin','Tanuki'}; DEBT={n:d['debt'] for n,d in RSC.items() if d['debt'] and d['kind']=='Kingdom Card'}
EVENTS=[n for n,d in RSC.items() if d['kind']=='Event']; PROPH=[n for n,d in RSC.items() if d['kind']=='Prophecy']; RSK=[n for n,d in RSC.items() if d['kind']=='Kingdom Card']
BASEK=[n for n,d in CARDS.items() if d['set']=='Base 2E' and n not in BASIC]; PROSK=[n for n,d in CARDS.items() if d['set']=='Prosperity 2E' and n not in BASIC]; INTK=[n for n,d in CARDS.items() if d['set']=='Intrigue 2E' and n not in BASIC]; SEAK=[n for n,d in CARDS.items() if d['set']=='Seaside 2E' and n not in BASIC]; ALLK=BASEK+INTK+PROSK+SEAK+RSK; assert len(ALLK)==129; assert (len(BASEK),len(PROSK),len(RSK),len(EVENTS),len(PROPH))==(26,25,25,10,15)
engine.DUR|={'Riverboat'}; TRE=[c for c in CARDS if CARDS[c]['t']]+['Curse']
MINE={'Alley','Artist','Change','Daimyo','Fishmonger','Gold Mine','Imperial Envoy','Kitsune','Litter','Mountain Shrine','Ninja','Poet','River Shrine','Riverboat','Ronin','Root Cellar','Rustic Village','Tanuki','Tea House','Aristocrat','Snake Witch'}
F1=['Rustic Village','Litter']; F2=['Tea House','Poet','Gold Mine','Alley','Daimyo','Root Cellar','Artist']; engine.FIRST[:0]=F1; engine.FIRST+=F2
engine.LAST[:0]=['Mountain Shrine','Kitsune','Ninja','Imperial Envoy','Ronin']; engine.LAST+=['Change','River Shrine','Tanuki','Riverboat','Fishmonger']; FIRST,LAST=engine.FIRST,engine.LAST; ORDER=set(FIRST+LAST)
BEST=['Imperial Envoy','Kitsune','Witch','Charlatan','Monument','Smithy','Mountain Shrine','Council Room','Tea House','Magnate','Litter','Samurai','Laboratory','Grand Market','Festival','Root Cellar','Militia','Ninja','Rabble','Craftsman','Bishop','Artisan','Gold Mine','Market','Bandit','Riverboat','Rustic Village','City','Poet',WV,'Village','Vault','Moat','Fishmonger','Alley','Artist']
PRACT=['Kitsune','Witch','Charlatan','Monument','Artisan','Craftsman','Tea House','Mountain Shrine','Samurai','Militia','Bandit','Workshop','River Shrine','Riverboat','Poet','Rustic Village','Bishop','Ninja','Rabble','Tanuki','Remodel','Fishmonger','Festival','Change','Gold Mine','Bureaucrat','Clerk','Torturer','Wharf','Sea Witch','Swindler','Merchant Ship','Bridge','Caravan','Monkey','Corsair','Pirate','Courtier','Patrol','Treasury','Ironworks','Sailor','Haven','Island','Native Village','Fishing Village','Steward','Masquerade','Minion','Cutpurse','Blockade','Lighthouse','Smithy','Council Room','Laboratory','Tide Pools','Nobles','Lurker','Outpost']
W={c:r for c,r in players.WHERE.items() if c in ALLK}; W.update({'Rustic Village':'village','Litter':'village','Tea House':'cantrip','Poet':'cantrip','Alley':'cantrip','Gold Mine':'cantrip','Artist':'cantrip','Daimyo':'cantrip','Root Cellar':'draw','Imperial Envoy':'draw','Ronin':'draw','Mountain Shrine':'draw','Kitsune':'attack','Ninja':'attack','River Shrine':'trash','Tanuki':'trash','Change':'trash','Fishmonger':'pay','Riverboat':'pay'}); assert set(W)==set(ALLK)
players.STRAT['Omen Chaser']=([('trash',1),('village',2),('draw',2),('cantrip',2),('money',1)],(.1,.35)); STRAT=players.STRAT
def plans(K,r):
  have={ro:[c for c in K if W[c]==ro] for ro in ROLE}; om=[c for c in K if c in OMENS]; pool=[n for n in STRAT if n!='Rush' or have['vp'] or have['gainer']]; r.shuffle(pool); pick=(pool+[r.choice(pool) for _ in range(5)])[:5]
  if om and 'Omen Chaser' not in pick and r.random()<.7: pick[r.randrange(5)]='Omen Chaser'
  out={}
  for p,n in zip(NAMES,pick):
    pl=[]
    for ro,q in STRAT[n][0]:
      cs=have[ro][:]; r.shuffle(cs); cs=cs[:2 if ro!='trash' else 1]
      for j,c in enumerate(cs): pl.append((c,max(1,q-q//2 if j==0 and len(cs)>1 else q//2 if j else min(q,4 if ro!='vp' else 7))))
    if n=='Rush' and 'Duke' in K: pl=[('Duchy',6)]+pl
    r.shuffle(om)
    for j,c in enumerate(om): pl=[(x,k) for x,k in pl if x!=c]; pl.insert(min(j,1),(c,(4 if j==0 else 3) if n=='Omen Chaser' else 2 if j==0 else 1))
    out[p]=[n,pl]
  for c in K:
    if not any(c==x for _,pl in out.values() for x,_ in pl): out[r.choice(NAMES)][1].insert(1,(c,1 if W[c] in('trash','attack') else 2))
  return out
players.plans=plans
def TY(c): d=CARDS[c]; return {t for t,f in dict(Action=d['a'],Treasure=d['t'],Victory=d['v'],Attack=d['at'],Reaction=d['re'],Duration=c in engine.DUR,Curse=c=='Curse',Omen=c in OMENS,Shadow=c in SHADOW,Command=c=='Daimyo').items() if f}
class Sun(Smart):
  def __init__(s,no,g,seed):
    for c in TRE: CARDS[c]['a']=False
    s.g=g; s.pro=g['prophecy']; s.E=g['events']; s.sun=12 if s.pro else 0; s.on=False; s.when=None; s.charl=False; s.dq=[]; s.boat={p:[] for p in NAMES}; s.pd=Counter(); s.gold=set(); s.gone=set(); s.cont=False; s.shr=s.bg=0; s.gh=set(); s.evs=[]
    super().__init__(no,g['kingdom'],seed); s.charl='Charlatan' in s.K; s.sup.update({c:q-s.sup[c] for c,q in dict(Copper=85,Silver=80,Gold=60,Curse=40,Province=15).items()}); assert [s.sup[c] for c in('Copper','Silver','Gold','Province','Curse')]==[85,80,60,15,40]; s.total=sum(s.sup.values())+50
  T=lambda s,c:c in COIN and (c!='Curse' or s.charl)
  act_on=lambda s,n:s.on and s.pro==n
  def reset(s,p): super().reset(p); s.dq=[]; s.shr=s.bg=0; s.gh=set(); s.cont=False
  # --- cards and piles
  def pop(s,p):
    if not s.D[p]: l,s.X[p]=s.X[p],[]; s.r.shuffle(l); s.D[p]=[c for c in l if c in SHADOW]+[c for c in l if c not in SHADOW]
    return s.D[p].pop() if s.D[p] else None
  def cost(s,c): return max(0,super().cost(c)-s.act_on('Flourishing Trade'))
  def opts(s,f): return sorted(c for c,q in s.sup.items() if q>0 and c not in DEBT and f(c))
  def over(s): return s.sup['Province']<=0 or s.sup['Colony']<=0 or s.empty()>=4
  def ends(s,buy): left=s.sup.copy(); left.subtract(buy); return left['Province']<=0 or left['Colony']<=0 or sum(q<=0 for q in left.values())>=4
  def prog(s): return max(1-s.sup['Colony']/12,1-s.sup['Province']/15,s.empty()/4,(s.t-4)/22)
  def worth(s,c): return DEBT[c]*.4+3.5 if c in DEBT else super().worth(c)
  def take(s,p,c,why):
    "Removes a card about to be played from the hand, or a Shadow card from the deck."
    if c in s.H[p]: s.H[p].remove(c); return 'HAND'
    assert c in SHADOW; s.D[p].remove(c); s.stats['Shadow from deck']+=1; return 'DECK'
  def play(s,p,c): f=s.take(p,c,None); s.ac-=1; s.put(p,c,f)
  def avail(s,p): return [c for c in s.H[p] if A(c) and c in ORDER|set(MULTI)]+[c for c in s.D[p] if c in SHADOW]
  # --- Prophecy
  def token(s,p):
    s.stats['Omen plays']+=1
    if s.sun:
      s.sun-=1
      if not s.sun:
        s.on=True; s.when=(s.t,p); s.stats['Prophecy active']=s.t
        if s.pro=='Enlightenment':
          for c in TRE:
            if c!='Curse' or s.charl: CARDS[c]['a']=True
        if s.pro=='Kind Emperor': s.emperor(p)
        if s.pro=='Divine Wind':
          s.flush(); new=s.g['wind']; s.calls.append(['set_kingdom_cards',dict(kingdom_cards=new,divine_wind=True)]); s.gone|=set(s.K); s.windsup={c:s.sup[c] for c in s.K}
          for c in s.K: s.total-=s.sup.pop(c)
          s.K=new; s.charl|='Charlatan' in new
          for c in new: s.sup[c]=12 if V(c) else 10; s.total+=s.sup[c]
          P=plans(new,s.r); s.plan={q:P[q][1] for q in NAMES}
  def emperor(s,p):
    o=s.safe(p,sorted(c for c,q in s.sup.items() if q>0 and A(c))) or sorted(c for c,q in s.sup.items() if q>0 and A(c))
    if o: n=s.own(p); good=[c for c,k in s.plan[p] if c in o and n[c]<k]; s.gain(p,max(good or o,key=lambda c:(s.worth(c),c)),'Kind Emperor','HAND'); s.stats['effect']+=1
  # --- gaining
  def gain(s,p,c,why,to=None,act='GAIN',frm='SUPPLY'):
    if frm=='SUPPLY' and s.sup[c]<=0: return False
    k=s.cost(c); tower=to is None and c in('Curse','Copper') and 'Watchtower' in s.H[p]; re=False
    if not tower:
      if s.act_on('Progress'): s.stats['effect']+=to!='DECK_TOP'; to='DECK_TOP'
      if s.act_on('Rapid Expansion') and (A(c) or s.T(c)): to='SET_ASIDE'; re=True; s.stats['effect']+=1
    s.bg+=p==s.a and s.buying
    if c=='Gold': s.gold.add(p)
    if p==s.a and s.act_on('Harsh Winter'):
      s.stats['effect']+=1
      if s.pd[c]: s.debt[p]+=s.pd[c]; s.stats['Harsh Winter debt']+=s.pd[c]; s.pd[c]=0
      else: s.pd[c]=2
    assert super().gain(p,c,why,to,act,frm)
    if re: next(b for b in s.B[p] if b[:2]==['Blockade',c])[0]='Rapid Expansion'
    if s.act_on('Bureaucracy') and (k>0 or c in DEBT) and s.sup['Copper']: s.stats['effect']+=1; s.gain(p,'Copper','Bureaucracy')
    if s.act_on('Growth') and s.T(c):
      o=s.opts(lambda x:s.cost(x)<k and x!='Curse') or s.opts(lambda x:s.cost(x)<k)
      if o: s.stats['effect']+=1; s.gain(p,s.pickgain(p,o),'Growth')
    return True
  # --- playing
  def target(s,p,m):
    l=[c for c in s.avail(p) if s.useful(p,c,c in s.H[p])]; good=[c for c in l if c not in MULTI and not(c=='Chapel')]
    if m in s.H[p] and len(good)>=2: return m
    return min(sorted(good),key=lambda c:BEST.index(c) if c in BEST else 50+(FIRST+LAST).index(c)) if good else None
  def multi(s,p,i):
    m=i.c; n=MULTI[m]; x=s.target(p,m)
    if not x: s.stats[m+' wasted']+=1; return
    k=s.put(p,x,s.take(p,x,m),m); i.kids.append(k)
    for _ in range(n-1): s.again(p,k,m)
    s.stats[f'x{n} {x}']+=1; s.hist.append((s.t,p,m,x,n))
  def do(s,p,i):
    c=i.c; a=A(c); reps=[]
    if p!=s.a: return engine.Game.do(s,p,i)   # Pirate, played on someone else's turn
    if a and c!='Daimyo': reps,s.dq=s.dq,[]
    if c in OMENS: s.token(p)
    if s.T(c):
      if a and not s.buying: s.np+=1; s.draw(p,1,c); s.ac+=1; s.stats['effect']+=1; s.stats['Treasure as Action']+=1; s.corsair(p,i)
      else:
        if s.act_on('Good Harvest') and c not in s.gh: s.bu+=1; s.co+=1; s.stats['effect']+=1
        s.gh.add(c)
        if s.act_on('Panic'): s.bu+=2
        if c=='Rice': s.bu+=1; n=len(set().union(*map(TY,s.inplay(p)))); s.co+=n; s.stats['Rice best']=max(s.stats['Rice best'],n)
        else: s.treasure(p,i)
    elif c in MINE: s.np+=1; s.mine(p,i)
    elif c in players.NEW: s.new(p,i)
    else: engine.Game.do(s,p,i)
    if a and s.act_on('Great Leader'): s.ac+=1; s.stats['effect']+=1
    if ATT(c) and s.act_on('Approaching Army'): s.co+=1; s.stats['effect']+=1
    for w in reps: w.kids.append(i); s.hist.append((s.t,p,'Daimyo',c,2)); s.stats['Daimyo replays']+=1; s.again(p,i,'Daimyo')
  def corsair(s,p,i):
    c=i.c
    if c in('Silver','Gold') and not s.corsd and i in s.P[p] and any(o!=p and p in hit for o,hit in s.cors): s.corsd=True; s.P[p].remove(i); s.trash.append(c); s.ev(p,'TRASH',c,'IN_PLAY',None,'Corsair'); s.stats['Corsair trash']+=1
  def mine(s,p,i):
    c=i.c; H=s.H[p]; d=lambda n:s.draw(p,n,c); foes=s.hit(c) if ATT(c) else []; junk=lambda:sorted([x for x in H if s.junk(p,x)],key=s.worth)
    if c=='Alley': d(1); s.ac+=1; H and s.disc(p,s.least(H,True),c)
    elif c=='Artist': s.ac+=1; d(sum(n==1 for n in Counter(s.inplay(p)).values()))
    elif c=='Change':
      if s.debt[p]: s.co+=3; s.stats['Change for coins']+=1
      elif H:
        x=(junk() or [s.least(H)])[0]; k=s.cost(x); s.tr(p,x,c); o=s.opts(lambda z:k<s.cost(z)<=(11 if s.prog()>.3 else k+6)) or s.opts(lambda z:s.cost(z)>k)
        if o: y=s.pickgain(p,o); s.debt[p]+=s.cost(y)-k; s.gain(p,y,c); s.stats['Change for '+y]+=1
    elif c=='Daimyo': d(1); s.ac+=1; s.dq.append(i)
    elif c=='Fishmonger': s.bu+=1; s.co+=1
    elif c=='Gold Mine':
      d(1); s.ac+=1; s.bu+=1
      if s.sup['Gold'] and s.debt[p]<=2 and s.prog()<.65: s.gain(p,'Gold',c); s.debt[p]+=4; s.stats['Gold Mine gold']+=1
    elif c=='Imperial Envoy': d(5); s.bu+=1; s.debt[p]+=2
    elif c=='Kitsune':
      need=s.ac==0 and any(s.useful(p,x,x in H) for x in s.avail(p)); cu=s.sup['Curse']>0 and foes; z={'curse','act' if need else 'coin'} if cu else {'coin','act' if need else 'silver'}
      if 'act' in z: s.ac+=2
      if 'coin' in z: s.co+=2
      if 'curse' in z: [s.gain(o,'Curse',c) for o in foes]
      if 'silver' in z: s.gain(p,'Silver',c)
    elif c=='Litter': d(2); s.ac+=2; s.debt[p]+=1
    elif c=='Mountain Shrine':
      s.co+=2; j=junk()
      if j: s.tr(p,j[0],c)
      if any(A(x) for x in s.trash): d(2); s.stats['Mountain Shrine cards']+=1
    elif c=='Ninja':
      d(1)
      for o in foes:
        while len(s.H[o])>3: s.disc(o,s.least(s.H[o],True),c)
    elif c=='Poet':
      d(1); s.ac+=1; x=s.pop(p)
      if x: ok=s.cost(x)<=3 and x not in DEBT; (H if ok else s.D[p]).append(x); s.ev(p,'REVEAL',x,'DECK','HAND' if ok else 'DECK_TOP',c)
    elif c=='River Shrine': [s.tr(p,x,c) for x in junk()[:2]]; s.shr+=1
    elif c=='Riverboat': s.boat[p].append(i); i.on=True
    elif c=='Ronin': d(max(0,7-len(H)))
    elif c=='Root Cellar': d(3); s.ac+=1; s.debt[p]+=3
    elif c=='Rustic Village':
      d(1); s.ac+=2; j=[x for x in H if s.green(x) or x=='Curse' and not s.T(x)]
      if len(j)>=2: [s.disc(p,x,c) for x in j[:2]]; d(1)
    elif c=='Tanuki': s.upgrade(p,c,2)
    elif c=='Tea House': d(1); s.ac+=1; s.co+=2
    elif c=='Aristocrat':
      n=s.inplay(p).count(c); s.ac+=3*(n in(1,5)); d(3*(n in(2,6))); s.co+=3*(n in(3,7)); s.bu+=3*(n in(4,8))
    elif c=='Snake Witch':
      d(1); s.ac+=1
      if len(set(H))==len(H) and s.sup['Curse'] and c in s.sup and i in s.P[p]:
        for x in H: s.ev(p,'REVEAL',x,'HAND',None,c)
        s.P[p].remove(i); s.sup[c]+=1; s.ev(p,'RETURN',c,'IN_PLAY',None,c); s.stats['Snake Witch returned']+=1; [s.gain(o,'Curse',c) for o in foes]
    else: raise SystemExit('no rule '+c)
  def useful(s,p,c,held=True):
    H=s.H[p][:]
    if held: H.remove(c)
    j=sum(s.junk(p,x) for x in H)
    if c in MULTI: return any(x not in MULTI and x!='Chapel' and s.useful(p,x,x in s.H[p]) for x in s.avail(p))
    if s.sun and c in OMENS: return True
    if c=='Change': return s.debt[p]>0 or j>0
    if c=='Tanuki': return j>0 or any(base(x) in(6,7) and not A(x) for x in H) and s.prog()>.4
    if c=='Ronin': return len(H)<7
    if c=='Root Cellar': return s.debt[p]<=3
    if c=='Imperial Envoy': return s.debt[p]<=5
    if c=='Alley': return True
    if c in MINE or s.T(c): return True
    return super().useful(p,c,held)
  def forge(s,p):
    "A very large hand has too many combinations to try, so only the nine least useful cards are considered."
    H=s.H[p]
    if len(H)<=9: return super().forge(p)
    s.H[p]=sorted(H,key=s.worth)[:9]
    try: return super().forge(p)
    finally: s.H[p]=H
  def act(s,p):
    l=s.avail(p); h={c for c in set(l) if s.useful(p,c,c in s.H[p])}; H=s.H[p]
    if s.dq:
      x=s.target(p,'Daimyo')
      if x and x!='Daimyo': return x
    m=next((c for c in(KC,'Throne Room') if c in h),None)
    if m:
      good=[c for c in l if c in h and c not in MULTI and c!='Chapel']
      if l.count(m)>1 and len(good)>=2 or len(good)==1 or not any(c in FIRST for c in good) or s.ac==1 and any(c in BEST[:18] for c in good): return m
      h-=set(MULTI)
    f=next((c for c in FIRST if c in h),None)
    if f: return f
    if s.act_on('Enlightenment') and 'Copper' in H and (s.D[p] or s.X[p]) and s.stats['effect']<400:
      z=s.D[p]+s.X[p]
      if (sum(COIN[x] for x in z if s.T(x))+sum(1.5 for x in z if A(x) and not s.T(x)))/len(z)>.9: return 'Copper'
    return next((c for c in LAST if c in h),None)
  # --- turn
  def start(s,p):
    H=s.H[p]; back=[b for b in s.B[p] if b[0]=='Biding Time']; fast=[b for b in s.B[p] if b[0]=='Rapid Expansion']; boats,s.boat[p]=s.boat[p],[]
    for b in back: s.fetch(p,b); s.stats['effect']+=1
    super().start(p)
    if s.act_on('Kind Emperor'): s.emperor(p)
    if s.act_on('Sickness'):
      s.stats['effect']+=1; bad=sum(s.green(x) or x=='Curse' for x in H)
      if bad>=2 or not s.sup['Curse'] or s.prog()>.7 and s.r.random()<.6: [s.disc(p,s.least(H,True),'Sickness') for _ in range(min(3,len(H)))]; s.stats['Sickness discard']+=1
      else: s.gain(p,'Curse','Sickness','DECK_TOP'); s.stats['Sickness curse']+=1
    for b in sorted(fast,key=lambda b:not A(b[1])): s.B[p]=[y for y in s.B[p] if y is not b]; s.put(p,b[1],'SET_ASIDE','Rapid Expansion')
    for _ in boats: x=s.g['boat']; s.ev(p,'PLAY',x,'SET_ASIDE',None,'Riverboat'); s.stats['Riverboat plays '+x]+=1; s.do(p,I(x))
  def buyable(s,p): return super().buyable(p)
  def debtbuy(s,p):
    if s.prog()>.75 or s.co>=8 and s.bu<2: return None
    n=s.own(p); l=[c for c,k in s.plan[p] if c in DEBT and s.sup[c]>0 and n[c]<k and s.co>=DEBT[c]-3-(c=='Artist')]; return l[0] if l and s.safe(p,l[:1]) and s.r.random()<.8 else None
  def pickevent(s,p,w):
    k=s.cost(w) if w else 0; H=s.H[p]; g=s.prog(); co=s.co; j=[x for x in H if s.junk(p,x)]; n=sum(bool(A(c)) for c in s.inplay(p)); r=s.r.random; own=s.own(p); acts=[c for c in s.avail(p) if s.useful(p,c,c in H) and c in PRACT]
    five=[c for c,q in s.plan[p] if s.sup[c] and own[c]<q and c not in DEBT and s.cost(c)==5 and A(c)]
    if s.over(): return None
    if w in('Colony','Province','Platinum'): return None
    for e in s.E:
      if e=='Receive Tribute' and len(s.mygains)>=3 and co>=5 and g<.8: return e
      if e=='Gather' and co>=7 and g<.6: return e
      if e=='Amass' and n==0 and co>=2 and k<5 and five: return e
      if e=='Continue' and not s.cont and co>=4 and k<=6 and g<.6 and r()<.5 and s.upto(4): return e
      if e=='Practice' and co>=3 and k<=5 and acts: return e
      if e=='Sea Trade' and co>=4 and k<=5 and n>=2 and g<.7 and sum(s.junk(p,x) for x in s.D[p]+H+s.X[p])>=3: return e
      if e=='Credit' and co>=2 and k<=4 and g<.65 and r()<.6 and (z:=s.credit(p)): s.cred=z; return e
      if e=='Kintsugi' and co>=3 and k<=4 and j: return e
      if e=='Asceticism' and co>=3 and k<=4 and j and (len(j)>=2 or k<=3): return e
      if e=='Foresight' and co>=2 and k<=3 and r()<.8 and any(A(x) and not s.T(x) for x in s.D[p]+s.X[p]): return e
  def credit(s,p):
    o=s.opts(lambda z:(A(z) or s.T(z)) and s.co<s.cost(z)<=8 and z!='Curse' and s.cost(z)<=s.co+5); return s.want(p,o) if o else None
  def event(s,p,e):
    H=s.H[p]; s.ev(p,'BUY',e); s.bu-=1; s.co-=base(e); s.debt[p]+=CARDS[e]['debt']; s.stats['event '+e]+=1; s.evs.append((s.t,p,e)); assert s.co>=0
    if e=='Amass':
      if not any(A(c) for c in s.inplay(p)):
        o=s.opts(lambda z:A(z) and s.cost(z)<=5); s.gain(p,s.pickgain(p,[c for c in o if s.cost(c)==5] or o),e)
    elif e=='Asceticism':
      for x in sorted([x for x in H if s.junk(p,x)],key=s.worth)[:s.co]: s.co-=1; s.tr(p,x,e)
    elif e=='Credit': c=s.cred; s.debt[p]+=s.cost(c); s.gain(p,c,e)
    elif e=='Foresight':
      seen=[]
      while x:=s.pop(p):
        s.ev(p,'REVEAL',x,'DECK',None,e)
        if A(x): s.endhand.append((p,s.aside(p,x,e,'DECK'))); break
        seen.append(x)
      for x in seen: s.away(p,x,'DISCARD',e)
    elif e=='Gather':
      for z in(3,4,5):
        o=s.opts(lambda x:s.cost(x)==z)
        if o: s.gain(p,s.pickgain(p,o),e)
    elif e=='Kintsugi':
      j=sorted([x for x in H if s.junk(p,x)],key=s.worth); x=j[0] if j else s.least(H); k=s.cost(x); s.tr(p,x,e)
      if p in s.gold:
        o=s.opts(lambda z:s.cost(z)<=k+2 and z!='Curse')
        if o: s.gain(p,s.pickgain(p,o),e); s.stats['Kintsugi gain']+=1
    elif e=='Practice':
      x=min([c for c in s.avail(p) if s.useful(p,c,c in H) and c in PRACT],key=PRACT.index); i=s.put(p,x,s.take(p,x,e),e); s.again(p,i,e); s.stats[f'Practice {x}']+=1; s.hist.append((s.t,p,e,x,2))
    elif e=='Receive Tribute':
      got=set(s.inplay(p))
      for _ in range(3):
        o=s.safe(p,s.opts(lambda z:A(z) and z not in got and not s.T(z)))
        if o: c=s.pickgain(p,o); got.add(c); s.gain(p,c,e)
    elif e=='Sea Trade': n=sum(bool(A(c)) for c in s.inplay(p)); s.draw(p,n,e); [s.tr(p,x,e) for x in sorted([x for x in H if s.junk(p,x)],key=s.worth)[:n]]
    elif e=='Continue':
      s.cont=True; o=s.opts(lambda z:A(z) and not s.T(z) and not ATT(z) and s.cost(z)<=4); c=s.pickgain(p,o); s.gain(p,c,e); s.buying=False
      if c in s.X[p]: s.X[p].remove(c); s.put(p,c,'DISCARD',e); s.stats['Continue plays']+=1
      s.ac+=1; s.bu+=1; s.phases(p)
  def pay(s,p): n=min(s.co,s.debt[p]); s.co-=n; s.debt[p]-=n
  def phases(s,p):
    n=0
    while s.ac>0 and (c:=s.act(p)): s.play(p,c); n+=1; assert n<400
    s.buying=True; s.treasures(p); s.pay(p); s.best=max(getattr(s,'best',(0,)),(s.co,s.t,p))
    if s.act_on('Flourishing Trade') and s.ac>0: s.stats['effect']+=s.ac; s.bu+=s.ac; s.ac=0
  def turn(s,p,x=0):
    s.reset(p); s.x=x; H=s.H[p]; s.turns[p]+=not x
    if H: s.calls.append(['log_starting_hand',dict(player_identifier=p,turn_number=s.t,hand=dict(Counter(H)),**s.ctx())])
    s.start(p); s.phases(p)
    while s.bu>0 and not s.debt[p]:
      f=s.finisher(p)
      if f: c=f[0]; s.closer='on purpose'
      else:
        c=s.want(p,s.buyable(p)); e=s.pickevent(p,c)
        if e: s.event(p,e); s.pay(p); continue
        if c not in('Colony','Province','Platinum'): c=s.debtbuy(p) or c
        if s.shr and not s.bg and c and c not in DEBT and s.cost(c)<=4 and s.cost(c)<=s.co: s.stats['River Shrine skipped buy']+=1; break
      if not c: break
      s.bu-=1; s.co-=s.cost(c); s.debt[p]+=DEBT.get(c,0); assert s.co>=0; s.gain(p,c,None,None,'BUY'); s.pay(p)
    if not s.greened:
      for i in [i for i in s.P[p] if i.c=='Treasury']: s.P[p].remove(i); s.D[p].append('Treasury'); s.ev(p,'TOPDECK','Treasury','IN_PLAY','DECK_TOP','Treasury'); s.stats['Treasury returns']+=1
    s.buying=False
    if not s.bg:
      for _ in range(s.shr):
        o=s.opts(lambda z:s.cost(z)<=4 and z!='Curse'); c=s.pickgain(p,s.safe(p,o) or o); s.gain(p,c,'River Shrine'); s.stats['River Shrine gain']+=1
    if s.act_on('Biding Time'):
      for c in H[:]: s.aside(p,c,'Biding Time')
    for c,n in Counter(H).items(): s.ev(p,'CLEANUP',c,'HAND',None,None,n)
    stay=[i for i in s.P[p] if i.stays(s.P[p])]
    for c,n in Counter(i.c for i in stay).items(): s.ev(p,'STAY_IN_PLAY',c,None,None,None,n)
    s.X[p]+=H[:]; H.clear()
    for i in s.P[p]:
      if i in stay: continue
      if s.act_on('Panic') and s.T(i.c): s.sup[i.c]+=1; s.ev(p,'RETURN',i.c,'IN_PLAY',None,'Panic'); s.stats['effect']+=1
      else: s.X[p].append(i.c)
    s.P[p]=stay; s.lastg[p]=s.mygains; extra=s.outp; s.br=s.qr=0; H+=[c for c in (s.pop(p) for _ in range(3 if extra else 5)) if c]
    for o,b in s.endhand: s.fetch(o,b)
    s.endhand=[]; s.flush(); own=sum(sum(s.own(q).values()) for q in s.N); assert sum(s.sup.values())+len(s.trash)+own==s.total,(sum(s.sup.values()),len(s.trash),own,s.total); assert min(s.sup.values())>=0
    if s.SNAP: s.snap(p)
    return extra
  def done(s,p):
    return super().done(p)
class Mix(Sun):
  SNAP=False
  def __init__(s,*a): s.snaps=[]; super().__init__(*a)
  def snap(s,p):
    C=lambda l:dict(Counter(l))
    s.snaps.append(dict(t=s.t,p=p,x=s.x,H={q:C(s.H[q]) for q in s.N},D={q:C(s.D[q]) for q in s.N},X={q:C(s.X[q]) for q in s.N},P={q:C(s.inplay(q)) for q in s.N},A={q:C(['Island|'+c for c in s.M[q]]+['Native Village|'+c for c in s.NV[q]]+[b[0]+'|'+b[1] for b in s.B[q]]) for q in s.N},trash=C(s.trash),sup={c:n for c,n in s.sup.items()},tok={q:s.tok[q] for q in s.N},sun=s.sun,debt={q:s.debt[q] for q in s.N},pd={c:n for c,n in s.pd.items() if n}))
  def smug(s): return [c for c in super().smug() if c not in DEBT]
  def forge(s,p):
    H=s.H[p]; k=[c for c in H if c not in DEBT]
    if len(k)==len(H): return super().forge(p)
    s.H[p]=k
    try: return super().forge(p)
    finally: s.H[p]=H
  def do(s,p,i):
    s.odd=i.c
    try: super().do(p,i)
    finally: s.odd=None
  def least(s,l,keep=False):
    if getattr(s,'odd',None)=='Upgrade' and any(c not in DEBT for c in l): l=[c for c in l if c not in DEBT]
    return super().least(l,keep)
def play(a,snap=False):
  no,g,seed=a; s=Mix(no,g,seed); s.SNAP=snap; s=s.run()
  for c in TRE: CARDS[c]['a']=False
  if not s: return None
  K=g['kingdom']; st=', '.join(f'{p} {s.strat[p]}' for p in s.N); gone=f" ({', '.join(s.empt)})" if s.why.startswith('four') else ''
  pro="none, because no Omen is in the game" if not s.pro else f"{s.pro} became active on turn {s.when[0]} ({s.when[1]})" if s.on else f"{s.pro} never became active ({s.sun} of 12 Sun tokens left)"
  note=f"SIMULATED game: played out by a script with computer-chosen strategies (mix.py game {no+1}, seed {seed}); not observed real play. Strategies: {st}. Prophecy: {pro}. Ended on turn {s.t}, on {s.last}'s turn: {s.why}{gone}."
  held=[]; [held.append(h) for h in s.held if h not in held]
  return dict(start=dict(player_names=s.N,uses_platinum_colony=True,expansion_set='Base 2E + Intrigue 2E + Prosperity 2E + Seaside 2E + Rising Sun',notes=note),setup=dict(kingdom_cards=K+([s.pro] if s.pro else [])+s.E,**({'riverboat_card':g['boat']} if g.get('boat') else {})),g=g,calls=s.calls,finish=dict(winner_identifier=s.win,final_scores=s.vp,placements=s.pl,final_decks=s.decks),turns=dict(s.turns),seed=seed,hist=s.hist,stats={k:v for k,v in s.stats.items() if v},best=s.best,strat=s.strat,why=s.why,empty=s.empt,last=s.last,t=s.t,closer=s.closer,held=held,when=s.when,sun=s.sun,evs=s.evs,snaps=s.snaps)
Mix.same=lambda s,x,k:[x]*(s.sup[x]>0) if x in DEBT else s.opts(lambda z:s.cost(z)==k)
Mix.lookev=True
bad=[c for c in ALLK if A(c) and c not in ORDER|set(MULTI)]; assert not bad,bad
