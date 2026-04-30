import sys
try:
    import PyPDF2
except ImportError:
    print("PyPDF2 not installed. Please install it.")
    sys.exit(1)

def read_pdf(file_path):
    try:
        with open(file_path, "rb") as f:
            reader = PyPDF2.PdfReader(f)
            text = ""
            for page in reader.pages:
                text += page.extract_text() + "\n"
            with open("temp_pdf.txt", "w", encoding="utf-8") as out:
                out.write(text)
            print("Successfully wrote to temp_pdf.txt")
    except Exception as e:
        print(f"Error reading PDF: {e}")

if __name__ == "__main__":
    if len(sys.argv) > 1:
        read_pdf(sys.argv[1])
    else:
        print("Please provide a PDF file path.")
