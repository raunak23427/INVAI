from pipeline import ROOT, run_and_save


FILES = ("01-v007.pdf", "08-v014.pdf", "judge-clean.pdf")


def process_payment_sample(filename):
    if filename not in FILES:
        raise ValueError("Unknown payment demo invoice.")
    source = ROOT / "invoice_dataset" / "app_ready" / filename
    return run_and_save(filename, source.read_bytes(), extraction_mode="local")
