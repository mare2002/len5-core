"""Plot the measured cohorts. Each panel is a single timing seed."""
from .minsc_progress import rows
from .minsc_report import PAIR, SEEDS, BASES
from collections import defaultdict
from matplotlib import use
use("Agg")
from matplotlib import pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.ticker import StrMethodFormatter
from pathlib import Path
import argparse

COLORS=("#006e93","#c04c24","#477a23","#5e498b")
LABELS=("1/4","2/4","4/4","Full")
ORDER=(*PAIR,"dual_four","full")


def export(fig,folder,name):
    fig.savefig(folder/(name+".png"),dpi=145,bbox_inches="tight",facecolor="white")
    plt.close(fig)


def performance(folder,data,validated,view):
    both=view=="integrated"
    zoom=view=="one_percent"
    parents=ORDER if both else PAIR
    fig,axs=plt.subplots(2,3,figsize=(15.5,7.6),sharey="row",sharex=True)
    for i,seed in enumerate(SEEDS):
        axs[0,i].set_title(f"Seed {seed}",fontweight="bold",loc="left")
        for j,key in enumerate(("cycles","misses")):
            ax=axs[j,i]
            ax.yaxis.set_major_formatter(StrMethodFormatter("{x:,.0f}"))
            if i==0:
                ax.set_ylabel(("Total cycles","Conditional misses")[j])
            if not both:
                ax.set_xscale("symlog",linthresh=2)
                ticks=[0,1,4,16,64,256]+([887] if zoom else [1024,4096,16384,41603])
                ax.set_xticks(ticks,[f"{t:,}" for t in ticks],rotation=35,ha="right",fontsize=9)
            else:
                ax.xaxis.set_major_formatter(StrMethodFormatter("{x:,.0f}"))
            ax.set_axisbelow(True)
            ax.grid(color="#dce1e4",linewidth=.7)
            ax.spines[["right","top"]].set_visible(False)
            for p,color in zip(parents,COLORS):
                group=[r for r in data if r["parent"]==p and int(r["seed"])==seed
                       and (not zoom or int(r["delta"])<=BASES[p][1]//100)]
                for style in ("other","passed","plain"):
                    def mark(r):
                        if r["profile"]==p:
                            return "plain"
                        return "passed" if r["profile"] in validated else "other"
                    xy=[(int(r["bits" if both else "delta"]),int(r[key])) for r in group if mark(r)==style]
                    if not xy:
                        continue
                    marker,alpha,size={"passed":("o",.82,34),"other":("x",.36,22),"plain":("D",1,58)}[style]
                    ax.scatter(*zip(*xy),marker=marker,c=color,alpha=alpha,s=size,linewidths=1,
                               **({} if marker=="x" else dict(edgecolors="white")))
                    if not both and style=="plain":
                        ax.axhline(xy[0][1],color=color,linestyle="--",alpha=.45,linewidth=.9)
    label={"one_percent":"Added implementation bits up to 1% of each base (759 or 887) · log scale above 2 bits",
           "added":"Added implementation bits · log scale above 2 bits",
           "integrated":"Total implementation bits including the base, transport and timing reserves"}[view]
    fig.supxlabel(label,fontsize=11)
    fig.suptitle("13 matched Embench calls per point    /    475,123 instructions    /    lower is better",
                 x=.05,y=1.04,ha="left",fontweight="bold",fontsize=15)
    handles=[Line2D([],[],color=c,lw=3,label=n) for _,c,n in zip(parents,COLORS,LABELS)]
    for m,n in (("D","Plain"),("o","Passes on all seeds"),("x","Other complete suite")):
        handles.append(Line2D([],[],marker=m,color="#354650",ls="",label=n))
    fig.legend(handles=handles,loc="upper center",frameon=False,ncol=len(handles),bbox_to_anchor=(.5,1.002))
    fig.tight_layout(pad=1.4)
    export(fig,folder,view)


def split(root,folder,targets):
    c={r["profile"]:r for r in rows(root,"costs")}
    groups=defaultdict(list)
    for r in targets:
        if r["profile"] and r["goal"] in ("minimum","learned","cross_strict","retain50","retain90","retain100"):
            groups[r["profile"]].append(r["goal"].replace("cross_strict","cross"))
    tags=[]
    vals=[]
    for p,label in zip(PAIR,LABELS):
        for k in (p,*sorted((k for k in groups if c[k]["parent"]==p),key=lambda k:int(c[k]["implementation_bits"]))):
            tags.append(label+"   "+("plain" if k==p else " / ".join(groups[k])))
            x=[int(c[k][v]) for v in ("sram_bits","rf","flops")]
            assert sum(x)==int(c[k]["implementation_bits"])
            vals.append(x)
    fig,ax=plt.subplots(figsize=(12,.53*len(tags)+1.8))
    left=[0]*len(tags)
    for values,name,color in zip(zip(*vals),("SRAM","RF","Flops and reserves"),COLORS):
        ax.barh(range(len(tags)),values,left=left,label=name,color=color,height=.72)
        left=[a+b for a,b in zip(left,values)]
    ax.set_yticks(range(len(tags)),tags)
    for j,total in enumerate(left):
        ax.text(total+1200,j,f"{total:,}",va="center")
    ax.set_xlim(0,1.13*max(left))
    ax.invert_yaxis()
    ax.spines[:].set_visible(False)
    ax.set_xlabel("Logical implementation bits")
    ax.set_title("Lowest-cost passing points for each target",loc="left",fontweight="bold",pad=30)
    ax.legend(loc="lower left",bbox_to_anchor=(0,.99),frameon=False,ncol=3)
    fig.tight_layout()
    export(fig,folder,"split")


def plot(root):
    folder=root/"figures"
    folder.mkdir(exist_ok=True)
    data=[r for r in rows(root,"whole") if r["schedule"] in ("mux","plain","staged")]
    groups=defaultdict(list)
    for r in data:
        if r["parent"] in PAIR:
            groups[r["profile"]].append(r)
    from .minsc_report import eligible
    valid={k for k,g in groups.items() if eligible([{key:int(r[key]) for key in
            ("seed","full_cycles","full_misses","base_cycles","base_misses")} for r in g])}
    for view in ("added","one_percent","integrated"):
        performance(folder,data,valid,view)
    split(root,folder,rows(root,"practical_targets"))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path)
    plot(parser.parse_args().root)
