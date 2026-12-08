"""Jev request builder for prompt v2: categories, relevance anchors, rules, company profile, API call."""
import json, os, time, urllib.request, urllib.error


def key():
    env = os.path.expanduser(os.environ.get('OPENROUTER_ENV', '~/.config/openrouter/env'))
    for line in open(env):
        line = line.strip()
        if line.startswith('export '):
            line = line[7:]
        if line.startswith('OPENROUTER_API_KEY='):
            return line.split('=', 1)[1].strip().strip('"').strip("'")
    raise SystemExit(f'OPENROUTER_API_KEY not found in {env}')


KEY = key()
PROFILE = ("Company group profile. Intiva: AI agents, recommendation, predictive analytics, vision analytics, intelligent automation, news portal & social media analytics/monitoring, "
           "social media intelligence and buzzer/amplification, web & mobile apps. Intek: intelligence IT, intelligence equipment, cyber security (not military hardware/weapons). "
           "eBdesk: big data, data science, GenAI for executive decision making. Clients include military, police, BIN (state intelligence) but open to all government buyers.")
PROMPT_VERSION = "v2"
CATS = {
 "ai_genai": "AI & GenAI: artificial intelligence, machine learning, generative AI, chatbots, AI agents, recommendation or predictive models",
 "bigdata_analytics": "Big Data & executive analytics: big data platforms, data warehouse/lake, data science, business intelligence, executive dashboards, decision-support analytics, data integration (satu data)",
 "intel_osint": "Intelijen & OSINT: open-source intelligence, media monitoring, news/online media analysis, social media intelligence/monitoring, sentiment analysis. Buying ad space in online media is NOT OSINT.",
 "socmed_buzzer": "Social media buzzer/amplification & opinion campaigns: managing social media accounts or campaigns (pengelolaan media sosial), producing or editing social media content (konten media sosial), kontra narasi, diseminasi informasi digital, cipta kondisi, opinion amplification, influencer/buzzer management. NOT ordinary advertising, advertorials, iklan, reklame, publications, printing, billboards, videotron, event promotion or media placement; those are Others.",
 "vision_surveillance": "Vision & surveillance: CCTV, video analytics, face recognition, ANPR/ETLE, surveillance cameras, drones/UAV for monitoring. NOT medical devices (USG, endoscope, x-ray, CT, surgical microscope, operating light, dental, lab equipment) even with cameras or imaging; those are Others.",
 "intel_cyber": "Intelligence tools & cyber: intelligence IT and equipment, lawful interception, signal/communications intelligence, digital forensics, cyber security, SOC, encryption/sandi",
 "automation_apps": "Automation & apps: software development, web or mobile applications, sistem informasi, e-government apps, websites, RPA/workflow automation",
 "supporting_tech": "Supporting tech: IT hardware (computers, servers, laptops), network/internet/bandwidth, data center, TIK infrastructure, software licenses, radio/telecom, IT maintenance. NOT generic electrical or building equipment (genset, AC, chiller, LED lamps, street lights, building UPS, mechanical-electrical, furniture, vehicles, photocopiers); those are Others.",
 "others": "Others (non-tech): construction, building/electrical equipment, vehicles, food, medical devices, advertising/publication/printing/events, consulting, any goods or services that are not information technology",
}
REL = [
 "0: not relevant at all, non-technology goods or services (whoever the buyer is)",
 "25: generic IT that the companies do not sell (plain PCs, printers, generic hardware, internet bandwidth, generic licenses)",
 "50: adjacent IT the companies could bid on as part of a bigger solution (sistem informasi, network/data center for an intelligence or analytics project, generic web apps)",
 "75: strong match to one of the companies' offerings (web/mobile apps, data analytics, CCTV/video analytics, cyber security, media monitoring)",
 "100: core offering: AI agents, big data/GenAI for executive decision making, social media intelligence, buzzer/amplification, intelligence IT or equipment, lawful intercept, vision analytics",
]
RULES = [
 "Relevance is about WHAT is bought, scored against the company profile. The buyer (police, military, BIN, any ministry) must not raise relevance. Non-technology items score near 0 regardless of the buyer.",
 "Ordinary advertising, advertorials, iklan, reklame, publications, printing, billboards, event promotion and paid media placement are Others with low relevance, not Social media buzzer and not OSINT. Social media account management and social media content production or editing (konten media sosial) stay Social media buzzer. Use Automation & apps only if the item is real software.",
 "Medical devices (USG, endoscope, x-ray, CT, dental, surgical microscope, operating light, lab equipment) are Others with near-0 relevance even when they include a camera or imaging.",
 "Generic electrical or building equipment (genset, AC, chiller, LED lamps, street lights, building UPS, mechanical-electrical works, furniture) is Others with near-0 relevance, not Supporting tech.",
]
LABELS = {k: v.split(':')[0] for k, v in CATS.items()}
RLAB = ["0 not relevant", "1 generic IT", "2 adjacent IT", "3 strong match", "4 core offering"]
FULL = {'ai_genai': 'AI & GenAI', 'bigdata_analytics': 'Big Data & executive analytics', 'intel_osint': 'Intelijen & OSINT',
        'socmed_buzzer': 'Social media buzzer/amplification & opinion campaigns', 'vision_surveillance': 'Vision & surveillance',
        'intel_cyber': 'Intelligence tools & cyber', 'automation_apps': 'Automation & apps', 'supporting_tech': 'Supporting tech',
        'others': 'Others (non-tech)'}


def build(items):
    # definitions and rules sent once in state; per-item questions carry short labels only (criteria are billed per question)
    state = {"context": "Indonesian government procurement packages (INAPROC). Each item is a package name (Indonesian) and the buying agency. " + PROFILE,
             "rules": RULES, "category_definitions": CATS, "relevance_levels": REL,
             "items": {str(i + 1): f"{it['name']} | instansi: {it['instansi']}" for i, it in enumerate(items)}}
    qs = {}
    for i in range(len(items)):
        n = str(i + 1)
        qs[f"c{n}"] = {"type": "choice", "instructions": f"Category of state.items[\"{n}\"], using state.category_definitions and state.rules.", "criteria": LABELS}
        qs[f"r{n}"] = {"type": "score", "instructions": f"Relevance of state.items[\"{n}\"] to the company group in state.context, using state.relevance_levels and state.rules.", "criteria": RLAB}
    return {"model": "typesafe/jev-1.14", "state": state, "questions": qs}


def call(body, retries=8):
    data = json.dumps(body).encode()
    for a in range(retries):
        req = urllib.request.Request("https://openrouter.ai/api/alpha/decisions", data=data,
                                     headers={"Authorization": "Bearer " + KEY, "Content-Type": "application/json", "X-Title": "inaproc-jev-full"})
        t = time.time()
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                return json.loads(r.read()), time.time() - t, len(data), a
        except urllib.error.HTTPError as e:
            msg = e.read().decode()[:500]
            if e.code in (408, 429, 500, 502, 503, 504) and a < retries - 1:
                time.sleep(min(60, 2 ** a)); continue
            raise RuntimeError(f"HTTP {e.code}: {msg}")
        except Exception:
            if a < retries - 1:
                time.sleep(min(60, 2 ** a)); continue
            raise


def batches(rows, bs=30, maxb=31000):
    # stay under ~32 KB: larger requests switch Jev to long-context mode
    out, i = [], 0
    while i < len(rows):
        n = bs
        while n > 1 and len(json.dumps(build(rows[i:i + n]))) > maxb: n -= 2
        out.append(rows[i:i + n]); i += n
    return out


def parse(batch, answers):
    res = []
    for k, it in enumerate(batch, 1):
        c, s = answers[f'c{k}'], answers[f'r{k}']
        if c.get('type') != 'choice' or s.get('type') != 'score' or c.get('choice') not in FULL:
            raise ValueError(f'bad answer {c} {s}')
        res.append((FULL[c['choice']], round(s['score'] * 25), round(c.get('confidence', 0), 3)))
    return res
