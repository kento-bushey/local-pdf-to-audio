import os
import re
import sys
import threading
import importlib.util
import subprocess
import numpy as np
import soundfile as sf
from flask import Flask, render_template, request, jsonify
from pdf2image import convert_from_path
import pytesseract
import ollama

try:
    import kokoro_onnx
except ImportError:
    pass

app = Flask(__name__)

progress_state = {
    "status": "Idle",
    "pct": 0,
    "generated_code": "",
    "project_dir": "",
    "folder_name": "",
    "final_text_path": "",
    "final_audio_path": ""
}

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/progress', methods=['GET'])
def get_progress():
    return jsonify(progress_state)

@app.route('/select-folder', methods=['GET'])
def select_folder():
    current_hint = request.args.get('current', os.path.expanduser("~"))
    if not os.path.exists(current_hint):
        current_hint = os.path.expanduser("~")
        
    script = """
import sys
import tkinter as tk
from tkinter import filedialog
root = tk.Tk()
root.withdraw()
root.wm_attributes('-topmost', 1)
path = filedialog.askdirectory(title="Select Target Output Folder", initialdir=sys.argv[1])
print(path)
"""
    try:
        result = subprocess.run([sys.executable, "-c", script, current_hint], capture_output=True, text=True)
        selected_directory = result.stdout.strip()
        if selected_directory:
            return jsonify({"selected_dir": selected_directory})
    except Exception:
        pass

    return jsonify({"selected_dir": None})

@app.route('/select-file', methods=['GET'])
def select_file():
    current_hint = request.args.get('current', os.path.expanduser("~"))
    if not os.path.exists(current_hint):
        current_hint = os.path.expanduser("~")
        
    script = """
import sys
import tkinter as tk
from tkinter import filedialog
root = tk.Tk()
root.withdraw()
root.wm_attributes('-topmost', 1)
path = filedialog.askopenfilename(
    title="Select File", 
    initialdir=sys.argv[1],
    filetypes=[("Text files", "*.txt"), ("All files", "*.*")]
)
print(path)
"""
    try:
        result = subprocess.run([sys.executable, "-c", script, current_hint], capture_output=True, text=True)
        selected_file = result.stdout.strip()
        if selected_file:
            return jsonify({"selected_file": selected_file})
    except Exception:
        pass

    return jsonify({"selected_file": None})

def run_ai_cleaning_phase(project_dir, folder_name, raw_text_content=None, max_retries=3):
    global progress_state
    raw_txt_path = os.path.join(project_dir, f"{folder_name}_raw.txt")
    cleaner_script_path = os.path.join(project_dir, "custom_cleaner.py")
    final_txt_path = os.path.join(project_dir, f"{folder_name}_cleaned.txt")

    if raw_text_content is None:
        with open(raw_txt_path, "r", encoding="utf-8") as f:
            full_raw_text = f.read()
    else:
        full_raw_text = raw_text_content
        with open(raw_txt_path, "w", encoding="utf-8") as f:
            f.write(full_raw_text)

    sample_text = full_raw_text[:1000]
    error_feedback = ""

    for attempt in range(max_retries):
        progress_state["status"] = f"AI Generation (Attempt {attempt + 1}/{max_retries})..."
        progress_state["pct"] = 75

        prompt = f"You are an expert data cleaning engineer analyzing OCR text.\nWrite a python function named `clean_book_text(text: str) -> str:` that fixes these issues using python strings and regex (`re`). You MUST use raw strings for all regex patterns.\nGuidelines:\n1. Re-join sentences split across lines by individual newlines, preserving true paragraphs.\n2. Clean up repeating headers or page numbers.\n3. Return ONLY valid executable python code. Do not wrap it in markdown.\n{error_feedback}\nSample Text:\n{sample_text}"
        
        response = ollama.generate(model='llama3.2', prompt=prompt)
        ai_code = response['response'].strip()
        
        if ai_code.startswith("```python"):
            ai_code = ai_code[9:]
        elif ai_code.startswith("```\n"):
            ai_code = ai_code[4:]
        if ai_code.endswith("```"):
            ai_code = ai_code[:-3]
            
        ai_code = ai_code.strip()
        progress_state["generated_code"] = ai_code
        
        with open(cleaner_script_path, "w", encoding="utf-8") as f:
            f.write(ai_code)

        progress_state["status"] = f"Executing Script (Attempt {attempt + 1}/{max_retries})..."
        progress_state["pct"] = 90
        
        try:
            if "custom_cleaner" in sys.modules:
                del sys.modules["custom_cleaner"]
                
            spec = importlib.util.spec_from_file_location("custom_cleaner", cleaner_script_path)
            cleaner_module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(cleaner_module)
            
            full_cleaned_text = cleaner_module.clean_book_text(full_raw_text)
            
            with open(final_txt_path, "w", encoding="utf-8") as f:
                f.write(full_cleaned_text)
                
            progress_state["status"] = "Done"
            progress_state["pct"] = 100
            progress_state["final_text_path"] = final_txt_path
            return

        except Exception as e:
            error_feedback = f"\nPREVIOUS ERROR: Your code threw this error during execution: {str(e)}\nFix the code to avoid this."

    progress_state["status"] = "Error: AI failed to generate working code after max retries."
    progress_state["pct"] = 100

def run_default_cleaning(project_dir, folder_name, raw_text_content):
    global progress_state
    final_txt_path = os.path.join(project_dir, f"{folder_name}_cleaned.txt")
    raw_txt_path = os.path.join(project_dir, f"{folder_name}_raw.txt")
    
    with open(raw_txt_path, "w", encoding="utf-8") as f:
        f.write(raw_text_content)

    progress_state["status"] = "Running default regex cleaner..."
    progress_state["pct"] = 50
    
    cleaned_text = re.sub(r'(?<![.,!?:;])\n+', ' ', raw_text_content)
    
    with open(final_txt_path, "w", encoding="utf-8") as f:
        f.write(cleaned_text)
        
    progress_state["status"] = "Done"
    progress_state["pct"] = 100
    progress_state["final_text_path"] = final_txt_path

def run_intelligent_pipeline(pdf_bytes, pdf_name, base_output_dir):
    global progress_state
    try:
        folder_name = os.path.splitext(pdf_name)[0]
        folder_name = re.sub(r'[\\/*?:"<>|]', "", folder_name).strip().replace(" ", "_")
        project_dir = os.path.join(base_output_dir, folder_name)
        os.makedirs(project_dir, exist_ok=True)
        
        progress_state["project_dir"] = project_dir
        progress_state["folder_name"] = folder_name
        
        raw_txt_path = os.path.join(project_dir, f"{folder_name}_raw.txt")
        
        progress_state["status"] = "Converting PDF pages into image layouts..."
        progress_state["pct"] = 5
        
        temp_path = os.path.join(project_dir, "temp_render.pdf")
        with open(temp_path, "wb") as temp_pdf:
            temp_pdf.write(pdf_bytes)
            
        pages = convert_from_path(temp_path, dpi=200)
        total_pages = len(pages)
        os.remove(temp_path)
        
        with open(raw_txt_path, "w", encoding="utf-8") as f:
            for i, page_image in enumerate(pages):
                current_page = i + 1
                progress_state["status"] = f"Running OCR on page {current_page} of {total_pages}..."
                progress_state["pct"] = int(5 + (current_page / total_pages) * 65)
                page_text = pytesseract.image_to_string(page_image)
                f.write(page_text + "\n\n")

        run_ai_cleaning_phase(project_dir, folder_name)
        
    except Exception as e:
        progress_state["status"] = f"Error: {str(e)}"
        progress_state["pct"] = 100

def run_tts_phase(text_filepath, output_dir):
    global progress_state
    
    VOICES_PATH = '/Users/kento/Desktop/Scripts/audiobook/kokoro/voices-v1.0.bin'
    MODEL_PATH = '/Users/kento/Desktop/Scripts/audiobook/kokoro/kokoro-v1.0.onnx'
    
    try:
        file_name = os.path.basename(text_filepath)
        base_name = os.path.splitext(file_name)[0]
        if base_name.endswith("_cleaned"):
            base_name = base_name.replace("_cleaned", "")
            
        output_path = os.path.join(output_dir, f"{base_name}.wav")
        
        progress_state["status"] = "Loading TTS model..."
        progress_state["pct"] = 5
        
        kokoro = kokoro_onnx.Kokoro(MODEL_PATH, VOICES_PATH)
        
        with open(text_filepath, "r", encoding="utf-8", errors="ignore") as f:
            text = f.read()

        raw_sentences = re.split(r'(?<=[.!?])\s+', text.strip())
        sentences = []
        max_len = 400
        
        for sentence in raw_sentences:
            sentence = sentence.strip()
            if not sentence:
                continue
            if len(sentence) <= max_len:
                sentences.append(sentence)
            else:
                sub_chunks = re.split(r'(?<=[,;])\s+', sentence)
                current_chunk = ""
                for sub in sub_chunks:
                    if len(current_chunk) + len(sub) <= max_len:
                        current_chunk += sub + " "
                    else:
                        if current_chunk:
                            sentences.append(current_chunk.strip())
                        if len(sub) > max_len:
                            words = sub.split()
                            temp_chunk = ""
                            for word in words:
                                if len(temp_chunk) + len(word) <= max_len:
                                    temp_chunk += word + " "
                                else:
                                    sentences.append(temp_chunk.strip())
                                    temp_chunk = word + " "
                            if temp_chunk:
                                current_chunk = temp_chunk
                        else:
                            current_chunk = sub + " "
                if current_chunk:
                    sentences.append(current_chunk.strip())
        
        total = len(sentences)
        
        all_samples = []
        sample_rate = None
        silence_duration = 0.4
        
        for i, sentence in enumerate(sentences):
            progress_state["status"] = f"Synthesizing audio: chunk {i+1} of {total}..."
            progress_state["pct"] = int(5 + (i / total) * 90)
            
            samples, rate = kokoro.create(sentence, voice='am_adam', speed=1.0)
            
            if sample_rate is None:
                sample_rate = rate
                
            silence = np.zeros(int(sample_rate * silence_duration))
            all_samples.append(samples)
            all_samples.append(silence)
            
        progress_state["status"] = "Saving final audio file..."
        progress_state["pct"] = 98
        
        combined = np.concatenate(all_samples)
        sf.write(output_path, combined, sample_rate)
        
        progress_state["status"] = "Done"
        progress_state["pct"] = 100
        progress_state["final_audio_path"] = output_path
        
    except Exception as e:
        progress_state["status"] = f"Error: {str(e)}"
        progress_state["pct"] = 100

        
@app.route('/process', methods=['POST'])
def process():
    global progress_state
    pdf_file = request.files.get('pdf')
    output_dir = request.form.get('output_dir')
    
    if not pdf_file or not output_dir:
        return jsonify({"error": "Missing input parameters"}), 400
        
    file_bytes = pdf_file.read()
    file_name = pdf_file.filename
    
    progress_state.update({
        "status": "Starting PDF threads...",
        "pct": 0,
        "generated_code": "",
        "project_dir": "",
        "folder_name": "",
        "final_text_path": "",
        "final_audio_path": ""
    })
    
    threading.Thread(target=run_intelligent_pipeline, args=(file_bytes, file_name, output_dir)).start()
    return jsonify({"message": "Pipeline processing started successfully."})

@app.route('/process-text-localpath', methods=['POST'])
def process_text_localpath():
    global progress_state
    text_filepath = request.form.get('text_filepath')
    output_dir = request.form.get('output_dir')
    mode = request.form.get('mode')
    
    if not text_filepath or not output_dir or not mode:
        return jsonify({"error": "Missing input parameters"}), 400
        
    if not os.path.exists(text_filepath):
        return jsonify({"error": "Target file does not exist locally"}), 400

    with open(text_filepath, "r", encoding="utf-8", errors="ignore") as f:
        raw_text_content = f.read()
        
    file_name = os.path.basename(text_filepath)
    folder_name = os.path.splitext(file_name)[0]
    folder_name = re.sub(r'[\\/*?:"<>|]', "", folder_name).strip().replace(" ", "_")
    project_dir = os.path.join(output_dir, folder_name)
    os.makedirs(project_dir, exist_ok=True)
    
    progress_state.update({
        "status": "Starting Text threads...",
        "pct": 5,
        "generated_code": "",
        "project_dir": project_dir,
        "folder_name": folder_name,
        "final_text_path": "",
        "final_audio_path": ""
    })
    
    if mode == 'ai':
        threading.Thread(target=run_ai_cleaning_phase, args=(project_dir, folder_name, raw_text_content)).start()
    elif mode == 'default':
        threading.Thread(target=run_default_cleaning, args=(project_dir, folder_name, raw_text_content)).start()
        
    return jsonify({"message": "Text processing started successfully."})

@app.route('/process-tts', methods=['POST'])
def process_tts():
    global progress_state
    text_filepath = request.form.get('text_filepath')
    output_dir = request.form.get('output_dir')
    
    if not text_filepath or not output_dir:
        return jsonify({"error": "Missing input parameters"}), 400
        
    if not os.path.exists(text_filepath):
        return jsonify({"error": "Target file does not exist locally"}), 400

    os.makedirs(output_dir, exist_ok=True)

    progress_state.update({
        "status": "Starting TTS thread...",
        "pct": 0,
        "generated_code": "",
        "final_audio_path": ""
    })
    
    threading.Thread(target=run_tts_phase, args=(text_filepath, output_dir)).start()
    return jsonify({"message": "TTS processing started successfully."})

@app.route('/retry-ai', methods=['POST'])
def retry_ai():
    global progress_state
    project_dir = progress_state.get("project_dir")
    folder_name = progress_state.get("folder_name")
    
    if not project_dir or not folder_name or not os.path.exists(project_dir):
        return jsonify({"error": "No valid active project to retry"}), 400
        
    progress_state.update({
        "status": "Restarting AI cleaning process...",
        "pct": 70,
        "generated_code": "",
        "final_text_path": ""
    })
    
    threading.Thread(target=run_ai_cleaning_phase, args=(project_dir, folder_name)).start()
    return jsonify({"message": "Retry started successfully."})

if __name__ == '__main__':
    print("Launching clean instance on port 8080...")
    app.run(host='127.0.0.1', port=8080, debug=False, use_reloader=False)