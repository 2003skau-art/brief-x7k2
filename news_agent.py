import os, re, sys, time, shutil, subprocess, difflib, datetime, email.utils, random
from itertools import zip_longest
from urllib.parse import urlparse
from zoneinfo import ZoneInfo
from xml.sax.saxutils import escape
import asyncio, requests, feedparser, edge_tts, trafilatura
from openai import OpenAI

# ================= CONFIG =================
TZ = ZoneInfo("Asia/Kolkata")
TARGET_MIN = 28                 # stop adding stories at this measured length
MIN_OK_MIN, MAX_OK_MIN = 18, 40 # outside this range the run fails (no publish)
WORDS_PER_STORY = 130
MAX_AGE_HOURS = 36
KEEP_EPISODES = 7
PACE_SECONDS = 6                # pause between LLM calls (free-tier rate limits)
VOICES = ["en-IN-NeerjaNeural", "en-IN-PrabhatNeural"]
UA = "Mozilla/5.0 (compatible; PersonalNewsBriefing/1.0)"

TOKEN = os.environ["FEED_TOKEN"]
BASE = os.environ["SITE_URL"].rstrip("/") + "/" + TOKEN
SITE = os.path.join("site", TOKEN)

# Order here = priority for de-duplication (specific categories first)
HINDU = "https://www.thehindu.com/"
IE = "https://indianexpress.com/section/"
FEEDS = {
    "India": [HINDU + "news/national/feeder/default.rss", IE + "india/feed/"],
    "Politics": [IE + "political-pulse/feed/"],
    "Economy": [IE + "business/economy/feed/", "https://www.livemint.com/rss/economy"],
    "Markets": ["https://www.livemint.com/rss/markets", "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms"],
    "Karnataka": [HINDU + "news/national/karnataka/feeder/default.rss", IE + "cities/bangalore/feed/"],
    "Technology": [IE + "technology/feed/", HINDU + "sci-tech/technology/feeder/default.rss"],
    "Science": [HINDU + "sci-tech/science/feeder/default.rss", IE + "technology/science/feed/"],
    "Cricket": [HINDU + "sport/cricket/feeder/default.rss", IE + "sports/cricket/feed/"],
    "Education": [HINDU + "education/feeder/default.rss", IE + "education/feed/"],
    "Health": [HINDU + "sci-tech/health/feeder/default.rss", IE + "lifestyle/health/feed/"],
    "Business": [HINDU + "business/feeder/default.rss", IE + "business/feed/"],
    "World": ["https://feeds.bbci.co.uk/news/world/rss.xml", "https://www.aljazeera.com/xml/rss/all.xml"],
    "Global technology": ["https://techcrunch.com/category/artificial-intelligence/feed/", "https://www.theverge.com/rss/index.xml"],
}
PLAY_ORDER = list(FEEDS)
GLOBAL = {"World", "Global technology"}
INDIA_SHARE = 0.80
LABEL = {"India": "National headlines", "Politics": "Indian politics", "Economy": "The Indian economy", "Markets": "Financial markets", "Karnataka": "Karnataka and Bengaluru", "Technology": "Technology in India", "Science": "Science and space", "Cricket": "Cricket", "Education": "Education and careers", "Health": "Health", "Business": "Business news", "World": "International headlines", "Global technology": "Global technology and artificial intelligence"}
INDIA_RE = re.compile(r"\b(?:India(?:n|ns)?|Bharat|Bengaluru|Bangalore|Karnataka|Delhi|Mumbai|Chennai|Hyderabad|Kolkata|RBI|SEBI|ISRO|BCCI|IPL|rupees|Lok Sabha|Rajya Sabha|Modi|Kerala|Tamil Nadu|Maharashtra|Gujarat|Punjab|Rajasthan|Uttar Pradesh|Bihar|Odisha|Assam|Telangana|Andhra Pradesh|Kashmir|Haryana|Madhya Pradesh|West Bengal|Chhattisgarh|Jharkhand|Goa|Uttarakhand|Himachal Pradesh|Manipur|Meghalaya|Mizoram|Nagaland|Tripura|Sikkim|Arunachal Pradesh)\b", re.I)
BANNED = re.compile(r"\b(?:that is because|this is because|it is important to note that|this comes at a time when|in a significant development|furthermore|moreover|it remains to be seen|moving on to|this highlights the importance of|in conclusion)\b", re.I)
RECENT = []

# Add words the voice mispronounces here
PRON = {"ISRO": "I S R O", "RBI": "R B I", "SEBI": "Sebi", "NSE": "N S E", "BSE": "B S E",
        "GDP": "G D P", "AI": "A I", "UPI": "U P I", "IPL": "I P L", "BCCI": "B C C I",
        "NASA": "Nasa", "WHO": "W H O"}

# ================= LLM (free tiers, auto-discovered models) =================
groq = OpenAI(base_url="https://api.groq.com/openai/v1",
              api_key=os.environ["GROQ_API_KEY"], timeout=60)
orr = OpenAI(base_url="https://openrouter.ai/api/v1",
             api_key=os.environ["OPENROUTER_API_KEY"], timeout=90)

def build_chain():
    chain = []
    try:
        avail = {m.id for m in groq.models.list().data}
        for m in ["llama-3.3-70b-versatile", "llama-3.1-8b-instant"]:
            if m in avail:
                chain.append((groq, m))
    except Exception as e:
        print("Groq model list failed:", e)
    try:
        data = requests.get("https://openrouter.ai/api/v1/models", timeout=30).json()["data"]
        free = [m for m in data if m["id"].endswith(":free")]
        pref = ("llama", "gemma", "qwen", "mistral", "deepseek")
        free.sort(key=lambda m: (not any(p in m["id"] for p in pref),
                                 -(m.get("context_length") or 0)))
        chain += [(orr, m["id"]) for m in free[:4]]
    except Exception as e:
        print("OpenRouter model list failed:", e)
    print("LLM chain:", [m for _, m in chain])
    return chain

CHAIN = []


def chat(prompt):
    for client, model in CHAIN:
        for attempt in range(2):
            try:
                r = client.chat.completions.create(
                    model=model,
                    temperature=0.3,
                    max_tokens=500,
                    messages=[
                        {"role": "user", "content": prompt}
                    ]
                )

                out = re.sub(
                    r"<think>.*?</think>",
                    "",
                    r.choices[0].message.content or "",
                    flags=re.S
                ).strip()

                if len(out.split()) >= 40:
                    time.sleep(PACE_SECONDS)
                    return out

                break

            except Exception as e:
                print(f"LLM error ({model}): {str(e)[:120]}")

                if "429" in str(e) or "rate" in str(e).lower():
                    time.sleep(20 * (attempt + 1))
                    continue

                break

    return None
    if __name__ == "__main__":
        main()
