from flask import Flask, render_template, request, redirect, url_for
import logging
import re
import time
import random
import requests
from bs4 import BeautifulSoup
import difflib
import os

app = Flask(__name__)

# ---------- CONFIG ----------
API_KEY = os.environ.get("SERPAPI_API_KEY") or "4f8268146348937b10d4b3aeaf3a92a1cb059d0eb5bea18aa84dc309149d106d"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )
}

DEFAULT_NUM_RESULTS = 5
FUZZY_OVERLAP_THRESHOLD = 0.45

# ---------- logging ----------
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# ---------- helpers ----------
def extract_visible_text(html: str) -> str:
    """Return visible text from HTML (remove scripts/styles)."""
    soup = BeautifulSoup(html or "", "lxml")
    for tag in soup(["script", "style", "noscript", "iframe"]):
        tag.decompose()
    text = soup.get_text(separator=" ")
    return " ".join(text.split()).lower()

def word_overlap_ratio(a: str, b: str) -> float:
    a_words = [w for w in re.findall(r"\w+", a.lower()) if len(w) > 2]
    if not a_words:
        return 0.0
    b_words = set(re.findall(r"\w+", b.lower()))
    overlap = sum(1 for w in a_words if w in b_words)
    return overlap / len(a_words)

def serpapi_search_rest(query: str, num_results: int = DEFAULT_NUM_RESULTS) -> list:
    """
    Use the SerpApi REST endpoint to retrieve organic result URLs.
    """
    endpoint = "https://serpapi.com/search.json"
    params = {
        "engine": "google",
        "q": query,
        "num": min(num_results, 10),
        "api_key": API_KEY,
        "hl": "en"
    }
    try:
        resp = requests.get(endpoint, params=params, headers=HEADERS, timeout=12)
        resp.raise_for_status()
        data = resp.json()
        urls = []
        for item in data.get("organic_results", []):
            link = item.get("link")
            if link:
                urls.append(link)
            if len(urls) >= num_results:
                break
        logger.info("SerpApi REST returned %d results for query (trunc): %s", len(urls), query[:120])
        return urls
    except requests.RequestException as e:
        logger.warning("SerpApi REST request failed: %s", e)
        return []
    except Exception as e:
        logger.exception("SerpApi REST parsing failed: %s", e)
        return []

def score_sentence_against_page(sentence: str, page_text: str) -> float:
    if not page_text:
        return 0.0
    s = sentence.lower()
    pt = page_text.lower()
    if s in pt:
        return 1.0
    overlap = word_overlap_ratio(s, pt)
    seq = difflib.SequenceMatcher(None, s, pt[:5000]).ratio()
    score = max(overlap, seq)
    return max(0.0, min(1.0, score))

def score_sentence(sentence: str, num_results: int = 3) -> float:
    queries = [f'"{sentence}"', sentence]
    best_score = 0.0
    for q in queries:
        time.sleep(random.uniform(0.8, 1.6))
        urls = serpapi_search_rest(q, num_results=num_results)
        if not urls:
            continue
        for url in urls:
            try:
                r = requests.get(url, headers=HEADERS, timeout=10)
                if r.status_code != 200 or not r.text:
                    continue
                page_text = extract_visible_text(r.text)
                sscore = score_sentence_against_page(sentence, page_text)
                if sscore > best_score:
                    best_score = sscore
                if best_score >= 0.95:
                    return best_score
            except Exception as e:
                logger.debug("Error fetching %s : %s", url, e)
                continue
        if best_score >= 0.6:
            break
    return best_score

# ---------- Flask routes ----------
@app.route("/")
def home():
    return render_template("index.html", result=None, original_text="")

@app.route("/check", methods=["POST", "GET"])
def check():
    if request.method == "GET":
        return redirect(url_for("home"))

    text = request.form.get("text", "")
    if not text.strip():
        return render_template("index.html", result="Please enter text.", original_text=text)

    raw_sentences = re.split(r"[.!?]\s*", text)
    sentences = [s.strip() for s in raw_sentences if len(s.strip()) >= 15]

    total = len(sentences)
    if total == 0:
        return render_template("index.html",
                               result="No valid sentences found. Please enter longer sentences.",
                               original_text=text)

    logger.info("Checking %d sentences", total)
    sentence_scores = []
    for idx, sentence in enumerate(sentences, start=1):
        logger.info("Sentence %d/%d: %.120s", idx, total, sentence)
        try:
            score = score_sentence(sentence, num_results=3)
            sentence_scores.append(score)
            logger.info(" -> score %.3f", score)
        except Exception as e:
            logger.exception("Error scoring sentence: %s", e)
            sentence_scores.append(0.0)

    avg_score = sum(sentence_scores) / len(sentence_scores) if sentence_scores else 0.0
    percent = avg_score * 100.0

    if percent == 0.0:
        result_text = f"No plagiarism detected: {percent:.2f}% (0/{total} sentences found online)"
    else:
        matched_sentences = sum(1 for s in sentence_scores if s >= FUZZY_OVERLAP_THRESHOLD)
        result_text = f"Plagiarism Detected: {percent:.2f}% ({matched_sentences}/{total} sentences had meaningful matches)"

    for i, s in enumerate(sentence_scores, start=1):
        logger.info("SENTENCE %d score=%.3f", i, s)

    return render_template("index.html", result=result_text, original_text=text)

@app.errorhandler(404)
def not_found(e):
    return redirect(url_for("home"))

@app.errorhandler(405)
def method_not_allowed(e):
    return redirect(url_for("home"))

# Vercel requires this
if __name__ == '__main__':
    app.run(debug=True)
else:
    # For Vercel serverless
    app = app