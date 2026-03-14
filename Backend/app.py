import os
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from youtube_transcript_api import YouTubeTranscriptApi, TranscriptsDisabled, NoTranscriptFound
from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_community.vectorstores import FAISS
from langchain_core.prompts import PromptTemplate
from langchain_core.output_parsers import StrOutputParser
from langchain_core.runnables import RunnableParallel, RunnableLambda, RunnablePassthrough
from langchain_openai import ChatOpenAI, OpenAIEmbeddings

load_dotenv()

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Disk cache folder ─────────────────────────────────────────────────────────
# Every video's FAISS index is saved here as a folder
# e.g.  faiss_cache/G2YCE9Y_eX8/index.faiss
#                               /index.pkl
CACHE_DIR = "faiss_cache"
os.makedirs(CACHE_DIR, exist_ok=True)

# ── RAM cache: video_id → chain ───────────────────────────────────────────────
# Loaded from disk on first use, stays in RAM for fast repeated access
video_chains: dict = {}
video_chunk_counts: dict = {}

# ── Shared objects ────────────────────────────────────────────────────────────
embeddings = OpenAIEmbeddings(model="text-embedding-3-small")
llm = ChatOpenAI(model="gpt-3.5-turbo", temperature=0.7)
parser = StrOutputParser()
splitter = RecursiveCharacterTextSplitter(chunk_size=800, chunk_overlap=100)

prompt = PromptTemplate(
    input_variables=["context", "question"],
    template="""
You are a helpful assistant that answers questions about a YouTube video.
Use ONLY the context below to answer.
If the answer is not in the context, say "I don't know".

Context: {context}
Question: {question}
Answer:"""
)

# ── Request models ────────────────────────────────────────────────────────────
class LoadRequest(BaseModel):
    video_id: str

class ChatRequest(BaseModel):
    video_id: str
    question: str

# ── Helper: build chain from a vectorstore ────────────────────────────────────
def build_chain_from_vectorstore(vectorstore):
    retriever = vectorstore.as_retriever(
        search_type="similarity",
        search_kwargs={"k": 4}
    )

    def format_docs(docs):
        return "\n\n".join([doc.page_content for doc in docs])

    parallel_chain = RunnableParallel({
        "context": retriever | RunnableLambda(format_docs),
        "question": RunnablePassthrough()
    })

    return parallel_chain | prompt | llm | parser

# ── Routes ────────────────────────────────────────────────────────────────────

@app.get("/health")
def health():
    return {"status": "ok", "cached_videos": list(video_chains.keys())}


@app.post("/load")
def load_video(req: LoadRequest):
    video_id = req.video_id
    cache_path = os.path.join(CACHE_DIR, video_id)

    # ── LEVEL 1: Already in RAM → return instantly ────────────────────────
    if video_id in video_chains:
        return {
            "status": "ok",
            "chunks": video_chunk_counts[video_id],
            "source": "ram"      # came from RAM
        }

    # ── LEVEL 2: Saved on disk → load from disk, skip OpenAI ─────────────
    if os.path.exists(cache_path):
        vectorstore = FAISS.load_local(
            cache_path,
            embeddings,
            allow_dangerous_deserialization=True  # needed by LangChain
        )
        video_chains[video_id] = build_chain_from_vectorstore(vectorstore)

        # Read chunk count from the saved metadata file
        meta_file = os.path.join(cache_path, "meta.txt")
        chunks = int(open(meta_file).read()) if os.path.exists(meta_file) else 0
        video_chunk_counts[video_id] = chunks

        return {
            "status": "ok",
            "chunks": chunks,
            "source": "disk"     # came from disk, no OpenAI call made
        }

    # ── LEVEL 3: Never seen before → full pipeline ────────────────────────
    # 1. Fetch transcript
    try:
        ytt_api = YouTubeTranscriptApi()
        transcript = ytt_api.fetch(video_id, languages=["en"])
        full_text = " ".join([snippet.text for snippet in transcript.snippets])
    except TranscriptsDisabled:
        raise HTTPException(400, "Transcripts are disabled for this video.")
    except NoTranscriptFound:
        raise HTTPException(400, "No English transcript found.")
    except Exception as e:
        raise HTTPException(500, f"Failed to fetch transcript: {str(e)}")

    # 2. Chunk
    texts = splitter.split_text(full_text)
    if not texts:
        raise HTTPException(400, "Transcript is empty.")

    # 3. Embed + FAISS
    vectorstore = FAISS.from_texts(texts, embeddings)

    # 4. Save to disk so next restart doesn't need to re-embed
    os.makedirs(cache_path, exist_ok=True)
    vectorstore.save_local(cache_path)

    # Save chunk count in a small metadata file
    with open(os.path.join(cache_path, "meta.txt"), "w") as f:
        f.write(str(len(texts)))

    # 5. Store in RAM
    video_chains[video_id] = build_chain_from_vectorstore(vectorstore)
    video_chunk_counts[video_id] = len(texts)

    return {
        "status": "ok",
        "chunks": len(texts),
        "source": "fresh"    # full pipeline ran, OpenAI was called
    }


@app.post("/chat")
def chat(req: ChatRequest):
    if req.video_id not in video_chains:
        raise HTTPException(400, "Video not loaded. Call /load first.")

    try:
        answer = video_chains[req.video_id].invoke(req.question)
    except Exception as e:
        raise HTTPException(500, f"Chain error: {str(e)}")

    return {"answer": answer}


@app.delete("/unload/{video_id}")
def unload_video(video_id: str):
    """Remove from RAM only. Disk cache stays, so reload is instant next time."""
    if video_id in video_chains:
        del video_chains[video_id]
        del video_chunk_counts[video_id]
        return {"status": "removed from RAM, disk cache kept"}
    return {"status": "not in RAM"}


@app.delete("/delete/{video_id}")
def delete_video(video_id: str):
    """Remove from both RAM and disk. Forces full re-embed next time."""
    import shutil
    if video_id in video_chains:
        del video_chains[video_id]
        del video_chunk_counts[video_id]
    cache_path = os.path.join(CACHE_DIR, video_id)
    if os.path.exists(cache_path):
        shutil.rmtree(cache_path)
        return {"status": "deleted from RAM and disk"}
    return {"status": "not found"}