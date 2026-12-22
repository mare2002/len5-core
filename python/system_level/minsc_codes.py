"""Physical exit exceptions distributed over independently indexed RF rows."""


class ExceptionCode:
    """Either store explicit slot+direction or split them with a consistency check.

    The last word owns validity and optional probation. Fragment changes at other
    addresses may leave an apparently valid but unrelated prediction. This is
    intentional bounded aliasing. There is no location pointer or repair scan.
    """

    def __init__(self,spec):
        self.split=spec["minimal"]=="split"
        self.bits=spec["bits"]
        self.tag=spec.get("tag",0)
        self.hmask=(1<<spec["history"][-1])-1
        if self.bits not in (1,2) or len(spec["history"])!=(3 if self.split else 1):
            raise ValueError("one explicit bank or three fragments with one or two admission bits")
        self.maximum=(1<<self.bits)-1
        self.active=1 if self.bits==1 or spec.get("insert") else 2
        self.widths=(2,2,2+self.bits+self.tag) if self.split else (4+self.bits+self.tag,)

    def stamp(self,pc,h):
        # Service sees 25 bundle bits. The remaining PC is neither saved nor consulted.
        s=pc>>5 & ((1<<25)-1)
        x=h&self.hmask
        s^=s>>11
        return (s^(s>>5)^x^(x>>8)^(x>>23)) & ((1<<self.tag)-1)

    def payload(self,banks,keys,pc,h):
        tail=banks[-1][keys[-1]]
        if tail is None:
            return None
        code,tag,age=tail
        if tag!=self.stamp(pc,h):
            return None
        if self.split:
            a,b=banks[0][keys[0]],banks[1][keys[1]]
            if a^b!=code:
                return None
            code=a|(b<<2)
        return code&7,bool(code&8),age

    def vote(self,banks,keys,pc,h,s):
        r=self.payload(banks,keys,pc,h)
        if r is None or r[0]!=s or r[-1]<self.active:
            return (None,)
        return (0 if r[1] else -1,)

    @staticmethod
    def write(bank,j,value,stats):
        if bank[j]!=value:
            bank[j]=value
            stats["sc_writes"]+=1
        else:
            stats["sc_silent"]+=1

    def service(self,banks,keys,pc,h,e,taken,stats):
        if e.slot>e.p:
            return
        stats["sc_live_reads"]+=len(keys)
        r=self.payload(banks,keys,pc,h)
        at=keys[-1]
        owner=banks[-1]
        old=owner[at]
        if e.primary==taken:
            # Penalize only a contradiction at the actual serviced position.
            if r is None or r[0]!=e.slot or r[1]==taken:
                return
            stats["sc_updates"]+=1
            stats["sc_evictions"]+=r[2]==1
            self.write(owner,at,(*old[:2],r[2]-1) if r[2]>1 else None,stats)
            return
        stats["sc_updates"]+=1
        if r and r[:2]==(e.slot,taken):
            self.write(owner,at,(*old[:2],min(self.maximum,r[2]+1)),stats)
            return
        if old is not None:
            stats["sc_collisions"]+=1
            stats["sc_evictions"]+=1
        stats["sc_installs"]+=1
        code=(int(taken)<<3)|e.slot
        if self.split:
            a,b=code&3,code>>2
            self.write(banks[0],keys[0],a,stats)
            self.write(banks[1],keys[1],b,stats)
            code=a^b
        self.write(owner,at,(code,self.stamp(pc,h),1),stats)
