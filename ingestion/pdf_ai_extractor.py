import io
import re
import sys
import json
import base64
import pdfplumber
from pathlib import Path
from PIL import Image

try:
    import pytesseract
except ImportError:
    pytesseract = None

# Setup path fallback for execution environments
try:
    from config import OPENAI_API_KEY
except ImportError:
    sys.path.append(str(Path(__file__).resolve().parent.parent))
    from config import OPENAI_API_KEY

def check_pdf_is_scanned(pdf_bytes_or_path) -> bool:
    """Checks if a PDF has little to no embedded text characters (indicating a scanned document)."""
    try:
        # Check if it's path or bytes
        pdf_file = pdf_bytes_or_path
        if isinstance(pdf_bytes_or_path, bytes):
            pdf_file = io.BytesIO(pdf_bytes_or_path)
            
        with pdfplumber.open(pdf_file) as pdf:
            total_chars = 0
            for page in pdf.pages:
                text = page.extract_text()
                if text:
                    total_chars += len(text.strip())
            
            # Less than 150 characters across all pages indicates it's likely scanned
            is_scanned = total_chars < 150
            print(f"[*] AI Extractor: Scanned check - Total chars extracted: {total_chars}. Is scanned: {is_scanned}")
            return is_scanned
    except Exception as e:
        print(f"[!] AI Extractor: Scanned check failed: {e}")
        return True # Default to True to trigger OCR on safety side

def ocr_pdf_locally(pdf_bytes_or_path, lang: str = 'eng') -> str:
    """Renders PDF pages to images and runs local pytesseract OCR to extract text.
    
    Args:
        pdf_bytes_or_path: Path string or raw bytes of the PDF.
        lang: Tesseract language code. Use 'eng' for English (default),
              'por' for Brazilian Portuguese, or '+'-joined for multiple (e.g. 'eng+por').
    """
    if pytesseract is None:
        print("[!] AI Extractor: pytesseract is not imported.")
        return ""
        
    try:
        pdf_file = pdf_bytes_or_path
        if isinstance(pdf_bytes_or_path, bytes):
            pdf_file = io.BytesIO(pdf_bytes_or_path)
            
        full_text = []
        with pdfplumber.open(pdf_file) as pdf:
            for i, page in enumerate(pdf.pages):
                print(f"[*] AI Extractor: Performing local OCR on page {i+1} (lang={lang})...")
                # Render to high resolution image
                p_img = page.to_image(resolution=200)
                pil_img = p_img.original # PIL Image object
                
                # Perform OCR with specified language
                page_text = pytesseract.image_to_string(pil_img, lang=lang)
                if page_text:
                    full_text.append(page_text)
                    
        return "\n--- Page Separator ---\n".join(full_text)
    except Exception as e:
        print(f"[!] AI Extractor: Local OCR failed: {e}")
        return ""

def call_openai_gpt_parser(text_content: str, base64_images: list[str] = None) -> list[dict]:
    """Calls OpenAI gpt-4o-mini to parse raw text or images into structured trade lists."""
    if not OPENAI_API_KEY or OPENAI_API_KEY == "your_openai_api_key_here":
        print("[!] AI Extractor: OpenAI API Key is missing. Skipping AI-based extraction.")
        return []
        
    import requests
    url = "https://api.openai.com/v1/chat/completions"
    
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {OPENAI_API_KEY}"
    }
    
    system_prompt = (
        "You are a precise Congressional financial disclosures data extractor.\n"
        "Your job is to read unstructured text or images containing transaction records and output a valid JSON array of trades.\n"
        "Each trade object must have the following keys:\n"
        "- ticker: Standard stock ticker symbol (e.g. 'AAPL', 'MSFT'). If ticker is not available but company name exists, output '--'.\n"
        "- asset_name: The company name or description (e.g. 'Netflix, Inc.').\n"
        "- tx_type: Must be exactly one of: 'Purchase', 'Sale', 'Sale (partial)', 'Exchange'.\n"
        "- tx_date: Transaction date formatted as YYYY-MM-DD. (Coerce from text, e.g. 12/15/2023 -> 2023-12-15).\n"
        "- amount: The transaction value range (e.g. '$1,001 - $15,000').\n"
        "- owner: Usually 'Self', 'Spouse', 'Joint', 'Child', or empty string if not specified.\n\n"
        "Provide ONLY the raw JSON array in your output. Do not include markdown code block backticks (like ```json), notes, or markdown."
    )
    
    messages = [
        {"role": "system", "content": system_prompt}
    ]
    
    # If base64 images are provided, use multimodal vision features
    if base64_images:
        print(f"[*] AI Extractor: Calling GPT-4o-Mini Vision API with {len(base64_images)} pages...")
        content_payload = [
            {"type": "text", "text": "Extract transactions from these disclosure pages:"}
        ]
        for b64 in base64_images:
            content_payload.append({
                "type": "image_url",
                "image_url": {"url": f"data:image/png;base64,{b64}"}
            })
        messages.append({"role": "user", "content": content_payload})
    else:
        print("[*] AI Extractor: Calling GPT-4o-Mini NLP API on OCR-extracted text...")
        messages.append({"role": "user", "content": f"Extract trades from this raw text:\n\n{text_content}"})
        
    payload = {
        "model": "gpt-4o-mini",
        "messages": messages,
        "temperature": 0.0,
        "max_tokens": 1500
    }
    
    try:
        response = requests.post(url, headers=headers, json=payload, timeout=30)
        if response.status_code != 200:
            print(f"[!] AI Extractor: OpenAI API call failed (Status {response.status_code}): {response.text}")
            return []
            
        res_json = response.json()
        raw_output = res_json['choices'][0]['message']['content'].strip()
        
        # Clean up any trailing backticks
        raw_output = re.sub(r'^```json\s*|\s*```$', '', raw_output, flags=re.MULTILINE).strip()
        
        trades = json.loads(raw_output)
        if isinstance(trades, list):
            print(f"[+] AI Extractor: Successfully extracted {len(trades)} trades via OpenAI.")
            return trades
        return []
    except Exception as e:
        print(f"[!] AI Extractor: OpenAI JSON parsing failed: {e}")
        return []

def extract_trades_from_pdf(pdf_bytes_or_path, lang: str = 'eng') -> list[dict]:
    """Unified AI extractor that performs scanned check, runs local OCR, and invokes GPT parser.
    
    Args:
        pdf_bytes_or_path: Path string or raw bytes of the PDF.
        lang: Tesseract language code for OCR. Defaults to 'eng'.
              Pass 'por' for Brazilian Portuguese asset declarations.
    """
    # 1. Check if scanned
    is_scanned = check_pdf_is_scanned(pdf_bytes_or_path)
    
    # 2. Extract text if NOT scanned, else perform OCR
    text_content = ""
    base64_images = []
    
    if not is_scanned:
        # Extract text directly
        try:
            pdf_file = pdf_bytes_or_path
            if isinstance(pdf_bytes_or_path, bytes):
                pdf_file = io.BytesIO(pdf_bytes_or_path)
            with pdfplumber.open(pdf_file) as pdf:
                text_content = "\n".join([page.extract_text() or "" for page in pdf.pages])
        except Exception as e:
            print(f"[!] AI Extractor: Standard text read failed: {e}. Falling back to OCR.")
            is_scanned = True
            
    if is_scanned:
        # Try local OCR first (with specified language)
        text_content = ocr_pdf_locally(pdf_bytes_or_path, lang=lang)
        
        if not text_content:
            # If local OCR failed or pytesseract is not found, render PIL images as base64 and use GPT Vision directly!
            print("[*] AI Extractor: Local OCR was empty. Preparing base64 images for GPT-4o-Mini Vision...")
            try:
                pdf_file = pdf_bytes_or_path
                if isinstance(pdf_bytes_or_path, bytes):
                    pdf_file = io.BytesIO(pdf_bytes_or_path)
                with pdfplumber.open(pdf_file) as pdf:
                    for page in pdf.pages:
                        p_img = page.to_image(resolution=150)
                        pil_img = p_img.original
                        
                        # Save to memory bytes
                        img_byte_arr = io.BytesIO()
                        pil_img.save(img_byte_arr, format='PNG')
                        img_bytes = img_byte_arr.getvalue()
                        b64_str = base64.b64encode(img_bytes).decode('utf-8')
                        base64_images.append(b64_str)
            except Exception as ex:
                print(f"[!] AI Extractor: Failed rendering pages to base64 images: {ex}")
                
    # 3. Call OpenAI GPT Parser
    if text_content:
        return call_openai_gpt_parser(text_content=text_content)
    elif base64_images:
        return call_openai_gpt_parser(text_content="", base64_images=base64_images)
        
    return []
