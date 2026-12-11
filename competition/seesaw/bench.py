import sys, os, importlib.util, multiprocessing as mp
LT=os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "local_test")
sys.path.insert(0, LT)
import mcc
from engine import run_match

def load(path):
    name=os.path.basename(path)[:-3]
    spec=importlib.util.spec_from_file_location(name,path); m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m.Bot

class SeesawExample:
    def seesaw(self, state):
        return "high" if mcc.equity(state["hole"], state["board"], sims=200) > 0.5 else "low"
    def act(self, state):
        strength = mcc.equity(state["hole"], state["board"], sims=200)
        if "my_side" in state:
            if state["my_side"] != state["opp_side"]:
                return {"action": "check" if state["to_call"] == 0 else "call"}
            if state["my_side"] == "low":
                strength = 1.0 - strength
        if "raise" in state["legal"] and strength > 0.7:
            return {"action": "raise", "amount": state["min_raise"]}
        if state["to_call"] == 0:
            return {"action": "check"}
        if strength > mcc.pot_odds(state["to_call"], state["pot"]):
            return {"action": "call"}
        return {"action": "fold"}

class Station:
    def act(self, s):
        return {"action": "call"} if "call" in s["legal"] else {"action": "check"}

import run_match as RM
def opp_factory(spec):
    if spec=="maniac": return RM.Maniac
    if spec=="random": return RM.RandomBot
    if spec=="example": return SeesawExample
    if spec=="station": return Station
    return load(spec)

def job(args):
    a, b, hands, seed = args
    r = run_match(load(a), opp_factory(b), hands=hands, seed=seed, variant="seesaw")
    return r

if __name__=="__main__":
    a=sys.argv[1]; opps=sys.argv[2].split(","); hands=int(sys.argv[3]); chunks=int(sys.argv[4]) if len(sys.argv)>4 else 8
    with mp.Pool(os.cpu_count()) as pool:
        for b in opps:
            rs=pool.map(job,[(a,b,hands,1000+i) for i in range(chunks)])
            vals=[r["bb100"] for r in rs]; m=sum(vals)/len(vals)
            sd=(sum((v-m)**2 for v in vals)/max(1,len(vals)-1))**.5/len(vals)**.5
            fa=sum(r["a"]["faults"] for r in rs); mx=max(r["a"]["ms_max"] for r in rs); mb=min(r["a"]["min_bank_ms"] for r in rs)
            ex=[e for r in rs for e in r["a"]["examples"]][:2]
            print(f"{os.path.basename(a)} vs {os.path.basename(b)}: {m:+.1f} ±{1.96*sd:.1f} bb/100 | faults {fa} maxms {mx:.1f} minbank {mb:.0f}", ex if ex else "", flush=True)
