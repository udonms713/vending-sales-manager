"""Deterministic asset URLs shared by HTTP delivery and launcher verification."""
import hashlib
from pathlib import Path
import re
from string import Template

if __package__:
    from .timestamps import SALES_DATE_LABELS
else:
    import runpy
    SALES_DATE_LABELS = runpy.run_path(str(Path(__file__).with_name("timestamps.py")))["SALES_DATE_LABELS"]


_REFERENCE = re.compile(r'(?P<attribute>\b(?:src|href))="(?P<url>/static/[^"?#]+\.(?:js|css))(?:\?[^\"]*)?"')


def index_source(app_dir: Path) -> str:
    return (app_dir / "templates/index_common.html").read_text(encoding="utf-8")


def render_index(app_dir: Path) -> str:
    static_root = (app_dir / "static").resolve()
    template = index_source(app_dir)
    if "<!-- product-image-editor:" in template:
        image_editor = Template((app_dir / "templates/product_image_editor.html").read_text(encoding="utf-8"))
        for kind, prefix in (("beverage", "product"), ("tobacco", "tobacco")):
            template = template.replace("<!-- product-image-editor:" + kind + " -->", image_editor.substitute(
                field_class="tobacco-image-field" if kind == "tobacco" else "",
                preview_class="tobacco-product-image" if kind == "tobacco" else "",
                file_id=prefix + "-image-file", background_id=prefix + "-background-removal",
                help_id=prefix + "-image-help", preview_area_id=prefix + "-image-preview-area",
                preview_id=prefix + "-image-preview", preview_note_id=prefix + ("-image-note" if kind == "tobacco" else "-image-preview-note"),
                cancel_id=prefix + "-image-cancel", reprocess_id=prefix + "-image-reprocess"))
    if "<!-- sales-header:" in template or "{{sales." in template:
        header = Template((app_dir / "templates/sales_header.html").read_text(encoding="utf-8"))
        labels = dict(re.findall(r'data-sales-label="(\w+)">([^<]+)', header.template))
        labels.update(SALES_DATE_LABELS)
        for kind, prefix in (("beverage", "confirmation"), ("tobacco", "tobacco")):
            previous_id = prefix + "-previous"
            previous_control = (
                f'<input id="{previous_id}" type="datetime-local" step="1" required>' if kind == "beverage"
                else f'<output id="{previous_id}" class="sales-previous-summary" aria-live="polite">—</output>'
            )
            template = template.replace("<!-- sales-header:" + kind + " -->", header.substitute(
                header_id=prefix + "-header", previous_id=previous_id,
                previous_control=previous_control, current_id=prefix + "-current", note_id=prefix + "-note",
                previous_label=labels["previous"], current_label=labels["current"], generic_label=labels["generic"]))
        for key, value in labels.items():
            template = template.replace("{{sales." + key + "}}", value)

    def versioned(match):
        url = match["url"]
        resource = (static_root / url.removeprefix("/static/")).resolve()
        resource.relative_to(static_root)
        digest = hashlib.sha256(resource.read_bytes()).hexdigest()
        return f'{match["attribute"]}="{url}?v={digest}"'

    return _REFERENCE.sub(versioned, template)
