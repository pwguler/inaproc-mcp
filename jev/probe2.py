import csv,json,sys,collections
from jevlib import build, build_compact, call
rows=list(csv.DictReader(open('sample1000.csv')))[:60]
def run(builder,bs,tag):
    out=[];tok=0;cost=0;mx=0
    for s in range(0,len(rows),bs):
        b=rows[s:s+bs]; body=builder(b); r,dt,sz,a=call(body); mx=max(mx,sz)
        tok+=r['usage']['input_tokens']; cost+=r['usage']['cost']
        for i in range(len(b)):
            c=r['answers'][f"c{i+1}"]; q=r['answers'][f"r{i+1}"]
            out.append((c.get('choice'),round(q.get('score',-1)*25)))
    print(tag,'bs',bs,'tok/item',tok/len(rows),'cost',cost,'maxbytes',mx,flush=True)
    return out
A=run(build,1,'v1')
B=run(build_compact,1,'compact')
C=run(build_compact,int(sys.argv[1]),'compact')
D=run(build,10,'v1')
json.dump({'A':A,'B':B,'C':C,'D':D},open('probe2.json','w'))
for nm,X in [('B',B),('C',C),('D',D)]:
    print(nm,'cat agree with A',sum(a[0]==x[0] for a,x in zip(A,X)),'/60','mean |drel|',sum(abs(a[1]-x[1]) for a,x in zip(A,X))/60)
for r,a,b,c,d in zip(rows,A,B,C,D):
    if len({a[0],b[0],c[0],d[0]})>1: print(r['name'][:70],'|',a,b,c,d)
