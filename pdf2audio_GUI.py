import os
import re
import sys
import tkinter as tk
from tkinter import filedialog
from pdf2image import convert_from_path
import pytesseract
from PIL import Image

# ==========================================
# CONFIGURATION - CHANGE YOUR DEFAULT PATHS HERE
# ==========================================
# os.path.expanduser("~") automatically resolves to /Users/yourusername
DEFAULT_INPUT_DIR = os.path.join(os.path.expanduser("~"), "Downloads")
DEFAULT_OUTPUT_DIR = "/Users/kento/Desktop/Scripts/audiobook/Testing"
# ==========================================

def select_file_and_folder():
    """Opens native system dialogs with preset default locations."""
    root = tk.Tk()
    root.withdraw()
    
    # Ensure our configured defaults actually exist on the system before trying to call them
    initial_input = DEFAULT_INPUT_DIR if os.path.exists(DEFAULT_INPUT_DIR) else os.path.expanduser("~")
    initial_output = DEFAULT_OUTPUT_DIR if os.path.exists(DEFAULT_OUTPUT_DIR) else os.path.expanduser("~")
    
    print(f"Opening file selector (Defaulting to: {initial_input})...")
    pdf_path = filedialog.askopenfilename(
        title="Select Scanned PDF File",
        initialdir=initial_input,
        filetypes=[("PDF Files", "*.pdf")]
    )
    if not pdf_path:
        print("No file selected. Exiting.")
        sys.exit()
        
    print(f"Selected PDF: {os.path.basename(pdf_path)}")
    
    print(f"\nOpening folder selector (Defaulting to: {initial_output})...")
    base_output_dir = filedialog.askdirectory(
        title="Select Base Output Folder",
        initialdir=initial_output
    )
    if not base_output_dir:
        print("No output folder selected. Exiting.")
        sys.exit()
        
    print(f"Selected Output Directory: {base_output_dir}\n")
    return pdf_path, base_output_dir

def setup_project_workspace(pdf_path, base_output_dir):
    """Creates a subfolder named after the PDF to isolate the project steps."""
    pdf_filename = os.path.basename(pdf_path)
    folder_name = os.path.splitext(pdf_filename)[0]
    folder_name = re.sub(r'[\\/*?:"<>|]', "", folder_name).strip().replace(" ", "_")
    
    project_dir = os.path.join(base_output_dir, folder_name)
    os.makedirs(project_dir, exist_ok=True)
    
    txt_output_path = os.path.join(project_dir, f"{folder_name}_ocr_extracted.txt")
    return project_dir, txt_output_path

def ocr_pdf_with_progress(pdf_path, txt_output_path):
    """Converts PDF pages to images and uses Tesseract to extract raw text."""
    print("Step 1: Converting PDF pages into images for OCR processing...")
    try:
        pages = convert_from_path(pdf_path, dpi=200)
    except Exception as e:
        print(f"\nError converting PDF to images: {e}")
        print("Make sure 'poppler' is installed via Homebrew: brew install poppler")
        sys.exit()
        
    total_pages = len(pages)
    print(f"Successfully rendered {total_pages} pages. Starting optical character recognition...\n")
    
    with open(txt_output_path, "w", encoding="utf-8") as f:
        for i, page_image in enumerate(pages):
            try:
                page_text = pytesseract.image_to_string(page_image)
                f.write(page_text + "\n\n")
            except Exception as e:
                print(f"\nError processing page {i+1}: {e}")
                print("Make sure 'tesseract' is installed via Homebrew: brew install tesseract")
                sys.exit()
            
            current_page = i + 1
            pct = int(current_page / total_pages * 100)
            bar = ('█' * (pct // 5)).ljust(20)
            
            sys.stdout.write(f"\r[{bar}] {pct}% ({current_page}/{total_pages} pages OCR'd)")
            sys.stdout.flush()
            
    print(f"\n\nDone! Scanned text file successfully saved to:\n-> {txt_output_path}")

if __name__ == "__main__":
    # 1. User selects input and output locations (with working defaults)
    selected_pdf, base_dir = select_file_and_folder()
    
    # 2. Build out isolated workspace folder structure
    project_directory, target_txt_path = setup_project_workspace(selected_pdf, base_dir)
    print(f"Project directory built: {project_directory}")
    
    # 3. Process the scanned layout images through the OCR system
    ocr_pdf_with_progress(selected_pdf, target_txt_path)