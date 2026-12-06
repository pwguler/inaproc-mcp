import json, os, time, urllib.request, urllib.error
def key():
    env = os.path.expanduser(os.environ.get('OPENROUTER_ENV', '~/.config/openrouter/env'))
    for line in open(env):
        line=line.strip()
        if line.startswith('export '): line=line[7:]
        if line.startswith('OPENROUTER_API_KEY='): return line.split('=',1)[1].strip().strip('"').strip("'")
KEY=key()
CATS={
 "ai_genai":"AI & GenAI: artificial intelligence, machine learning, generative AI, chatbots, AI agents, recommendation or predictive models",
 "bigdata_analytics":"Big Data & executive analytics: big data platforms, data warehouse/lake, data science, business intelligence, executive dashboards, decision-support analytics, data integration (satu data)",
 "intel_osint":"Intelijen & OSINT: open-source intelligence, media monitoring, news/online media analysis, social media intelligence/monitoring, sentiment analysis",
 "socmed_buzzer":"Social media buzzer/amplification & opinion campaigns: pengelolaan media sosial, kontra narasi, diseminasi informasi digital, cipta kondisi, digital publicity/opinion campaigns, influencer/buzzer management",
 "vision_surveillance":"Vision & surveillance: CCTV, video analytics, face recognition, ANPR/ETLE, surveillance cameras, drones/UAV for monitoring",
 "intel_cyber":"Intelligence tools & cyber: intelligence IT and equipment, lawful interception, signal/communications intelligence, digital forensics, cyber security, SOC, encryption/sandi",
 "automation_apps":"Automation & apps: software development, web or mobile applications, sistem informasi, e-government apps, websites, RPA/workflow automation",
 "supporting_tech":"Supporting tech: IT hardware (computers, servers, laptops), network/internet/bandwidth, data center, TIK infrastructure, software licenses, radio/telecom, IT maintenance",
 "others":"Others (non-tech): construction materials, vehicles, food, medical, consulting, services or goods that are not information technology",
}
REL=[
 "0: not relevant at all, non-technology goods or services",
 "25: generic IT that the companies do not sell (plain PCs, printers, generic hardware, internet bandwidth, generic licenses)",
 "50: adjacent IT the companies could bid on as part of a bigger solution (sistem informasi, network/data center for an intelligence or analytics project, generic web apps)",
 "75: strong match to one of the companies' offerings (web/mobile apps, data analytics, CCTV/video analytics, cyber security, media monitoring)",
 "100: core offering: AI agents, big data/GenAI for executive decision making, social media intelligence, buzzer/amplification, intelligence IT or equipment, lawful intercept, vision analytics",
]
PROFILE=("Company group profile. Intiva: AI agents, recommendation, predictive analytics, vision analytics, intelligent automation, news portal & social media analytics/monitoring, "
 "social media intelligence and buzzer/amplification, web & mobile apps. Intek: intelligence IT, intelligence equipment, cyber security (not military hardware/weapons). "
 "eBdesk: big data, data science, GenAI for executive decision making. Clients include military, police, BIN (state intelligence) but open to all government buyers.")
def build(items):
    # items: list of dict name, instansi
    state={"context":"Indonesian government procurement packages (INAPROC). Each item is a package name (Indonesian) and the buying agency. "+PROFILE,
           "items":{str(i+1):f"{it['name']} | instansi: {it['instansi']}" for i,it in enumerate(items)}}
    qs={}
    for i in range(len(items)):
        n=str(i+1)
        qs[f"c{n}"]={"type":"choice","instructions":f"Which category best fits procurement item {n} in state.items?","criteria":CATS}
        qs[f"r{n}"]={"type":"score","instructions":f"How relevant is procurement item {n} in state.items as a sales opportunity for the company group profile in state.context?","criteria":REL}
    return {"model":"typesafe/jev-1.14","state":state,"questions":qs}
def call(body,retries=6):
    data=json.dumps(body).encode()
    for a in range(retries):
        req=urllib.request.Request("https://openrouter.ai/api/alpha/decisions",data=data,headers={"Authorization":"Bearer "+KEY,"Content-Type":"application/json","X-Title":"inaproc-jev-test"})
        t=time.time()
        try:
            with urllib.request.urlopen(req,timeout=180) as r:
                return json.loads(r.read()), time.time()-t, len(data), a
        except urllib.error.HTTPError as e:
            msg=e.read().decode()[:500]
            if e.code in (429,500,502,503,504) and a<retries-1:
                time.sleep(min(30,2**a)); continue
            raise RuntimeError(f"HTTP {e.code}: {msg}")
        except Exception as e:
            if a<retries-1: time.sleep(min(30,2**a)); continue
            raise

LABELS={k:v.split(':')[0] for k,v in CATS.items()}
RLAB=["0 not relevant","1 generic IT","2 adjacent IT","3 strong match","4 core offering"]
def build_compact(items):
    # definitions sent once in state; per-item questions carry short labels only (criteria are billed per question)
    state={"context":"Indonesian government procurement packages (INAPROC). Each item is a package name (Indonesian) and the buying agency. "+PROFILE,
           "category_definitions":CATS,"relevance_levels":REL,
           "items":{str(i+1):f"{it['name']} | instansi: {it['instansi']}" for i,it in enumerate(items)}}
    qs={}
    for i in range(len(items)):
        n=str(i+1)
        qs[f"c{n}"]={"type":"choice","instructions":f"Category of state.items[\"{n}\"], using state.category_definitions.","criteria":LABELS}
        qs[f"r{n}"]={"type":"score","instructions":f"Relevance of state.items[\"{n}\"] to the company group in state.context, using state.relevance_levels.","criteria":RLAB}
    return {"model":"typesafe/jev-1.14","state":state,"questions":qs}
