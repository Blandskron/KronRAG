"""Proceso aislado de PP-StructureV3. Recibe solo nombres de PDFs sintéticos."""

import contextlib
import json
import subprocess
import sys
import tempfile
from importlib.metadata import version
from pathlib import Path
from typing import Any


def emit(payload: dict[str, Any]) -> None:
    print("KRON_PADDLE_JSON " + json.dumps(payload, ensure_ascii=False), flush=True)


def main() -> None:
    with contextlib.redirect_stdout(sys.stderr):
        from paddleocr import PPStructureV3

        manifest = json.loads(Path("/experiment/models.json").read_text("utf-8"))
        models: dict[str, Any] = {}
        for role, entry in manifest.items():
            models[f"{role}_model_name"] = entry["name"]
            models[f"{role}_model_dir"] = f"/models/{entry['name']}"
        engine = PPStructureV3(
            **models,
            device="cpu",
            cpu_threads=4,
            enable_mkldnn=False,
            # Límite del detector en CPU; no modifica el PDF ni las etiquetas.
            text_det_limit_side_len=960,
            text_det_limit_type="max",
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            use_textline_orientation=False,
            use_seal_recognition=False,
            use_table_recognition=True,
            use_formula_recognition=False,
            use_chart_recognition=False,
            use_region_detection=True,
            format_block_content=False,
        )
    emit(
        {
            "ready": True,
            "versions": {n: version(n) for n in ("paddleocr", "paddlepaddle", "paddlex")},
        }
    )
    for line in sys.stdin:
        try:
            name = json.loads(line)["file"]
            if not isinstance(name, str) or Path(name).name != name or not name.endswith(".pdf"):
                raise ValueError("Nombre inválido.")
            with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(sys.stderr):
                prefix = str(Path(tmp) / "page")
                subprocess.run(
                    ["pdftoppm", "-r", "200", "-singlefile", "-png", f"/corpus/{name}", prefix],
                    check=True,
                    timeout=60,
                )
                pages = engine.predict(
                    input=prefix + ".png",
                    use_table_orientation_classify=False,
                    use_e2e_wired_table_rec_model=False,
                    use_e2e_wireless_table_rec_model=False,
                    use_ocr_results_with_table_cells=True,
                )
                if len(pages) != 1:
                    raise ValueError("Número de páginas inválido.")
                result = pages[0].json
                if not isinstance(result, dict):
                    raise ValueError("Resultado JSON inválido.")
                # Solo datos del modelo. Nunca se envían los textos de referencia al proceso.
            emit({"result": result})
        except (RuntimeError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
            emit({"error": type(error).__name__})


if __name__ == "__main__":
    main()
