import os

# Path folder utama
BASE_DIR = "/home/asep/myApps/hydrosolver"

# Output file
OUTPUT_FILE = "merge.txt"

def merge_files(base_dir, output_file):
    with open(output_file, "w", encoding="utf-8") as outfile:
        for root, dirs, files in os.walk(base_dir):
            for file in files:
                file_path = os.path.join(root, file)

                # Skip file merge.txt sendiri
                if os.path.abspath(file_path) == os.path.abspath(output_file):
                    continue

                # Full absolute path
                full_path = os.path.abspath(file_path)

                outfile.write("\n")
                outfile.write("=" * 100 + "\n")
                outfile.write(f"FILE: {full_path}\n")
                outfile.write("=" * 100 + "\n\n")

                try:
                    with open(file_path, "r", encoding="utf-8") as infile:
                        content = infile.read()
                        outfile.write(content)
                        outfile.write("\n\n")
                except Exception as e:
                    outfile.write(f"[ERROR membaca file: {e}]\n\n")

    print(f"Selesai. Semua file digabung ke {output_file}")

if __name__ == "__main__":
    merge_files(BASE_DIR, OUTPUT_FILE)
