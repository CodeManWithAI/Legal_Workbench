"""Page-level, region-aware extraction. Coordinates refer to the displayed original."""

from __future__ import annotations

import io
import re

from protocol import Rejected, overlap, rectangle


def _canonical(text):
    return re.sub(r"\s+", "", text).casefold()


def pdf(data, part, out):
    import pymupdf as fitz

    fitz.TOOLS.mupdf_display_warnings(False)
    fitz.TOOLS.mupdf_display_errors(False)
    with fitz.open(stream=data, filetype="pdf") as doc:
        if doc.needs_pass or not 0 < len(doc) <= 300:
            raise Rejected("请核对 PDF 加密状态或页数")
        if part == "probe" and len(doc) > 1:
            out.parts = [str(i) for i in range(1, len(doc) + 1)]
            return
        if part == "probe":
            part = "1"
        if (
            not isinstance(part, str)
            or not re.fullmatch("[1-9][0-9]{0,2}", part)
            or int(part) > len(doc)
        ):
            raise Rejected("PDF 页码超出范围")
        number = int(part)
        page = doc[number - 1]
        width, height = page.rect.width, page.rect.height
        if min(width, height) < 1 or max(width, height) > 40000:
            raise Rejected("PDF 画布尺寸无法核对")
        frame = rectangle(number, (0, 0, width, height), width, height)
        extra = {"rotation": page.rotation, "cropbox": list(page.cropbox)}

        # Raw text is in unrotated page space, including for /Rotate and /CropBox.
        def displayed(box):
            return fitz.Rect(box) * page.rotation_matrix & page.rect

        def location(box, **meta):
            return rectangle(number, box, width, height, **extra, **meta)

        scans = []
        flags = fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES
        for b, block in enumerate(
            page.get_text("dict", sort=True, flags=flags)["blocks"], 1
        ):
            for n, line in enumerate(block.get("lines", []), 1):
                value = "".join(span["text"] for span in line["spans"])
                box = displayed(line["bbox"])
                if not value.strip() or box.is_empty:
                    continue
                loc = location(box, block=b, line=n)
                if re.search(r"[\ufffd\x00-\x08\ue000-\uf8ff]", value):
                    scans.append(box)
                    out.issue(
                        "PDF_ENCODING",
                        "此处文字层有缺字或乱码，请对照原页核查",
                        "SERIOUS",
                        loc,
                    )
                    continue
                out.emit("TEXT", value, loc, direction=list(line["dir"]))
        native = list(out.units)
        for img in page.get_image_info():
            box = displayed(img["bbox"])
            if min(box.width, box.height) >= 8:
                scans.append(box)
        if not native:
            if not scans and not page.get_drawings() and not page.get_images():
                out.issue(
                    "EMPTY_PAGE",
                    "此页未见可读取内容，请核对是否为空白页",
                    "NORMAL",
                    frame,
                )
                return
            scans = [page.rect]
        if not scans:
            return
        frames = []
        from PIL import Image

        for box in sorted(scans, key=lambda r: -r.get_area()):
            if any(box in prev for prev in frames):
                continue
            if len(frames) >= 32:
                out.issue(
                    "REGION_LIMIT", "此页图片过多，剩余区域待补核", "BLOCK", frame
                )
                break
            frames.append(box)
            zoom = min(
                2.5,
                (8500000 / box.get_area()) ** 0.5,
                8000 / max(box.width, box.height),
            )
            pix = page.get_pixmap(
                matrix=fitz.Matrix(zoom, zoom),
                clip=box,
                alpha=False,
                colorspace=fitz.csRGB,
            )
            if min(pix.width, pix.height) < 8:
                out.issue(
                    "OCR_AREA_SMALL",
                    "图像区域过小，请放大原件核对",
                    "SERIOUS",
                    location(box),
                )
                continue
            img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            region = location(box)
            try:
                image_units = recognize(img, region, out)
            except (ImportError, OSError, RuntimeError):
                out.issue(
                    "OCR_UNAVAILABLE",
                    "此处图像暂时无法识别，请稍后恢复或补录",
                    "BLOCK",
                    region,
                )
                continue
            for unit in image_units:
                loc = unit["location"]
                loc.update(extra)
                matches = [u for u in native if overlap(u["location"], loc) > 0.55]
                if matches:
                    a, b = (
                        _canonical(unit["text"]),
                        _canonical("".join(u["text"] for u in matches)),
                    )
                    if a != b:
                        out.issue(
                            "PDF_CONFLICT",
                            "此处图像与原有文字层有差异，需对照核实",
                            "SERIOUS",
                            loc,
                        )
                        matches[0]["quality"]["alternate_ocr"] = unit["text"]
                    continue
                out.emit(unit["kind"], unit["text"], loc, **unit["quality"])
        if len(out.units) > len(native):
            out.units.sort(
                key=lambda u: (round(u["location"]["y"], 3), u["location"]["x"])
            )


def picture(data, ext, out):
    from PIL import Image, ImageOps

    Image.MAX_IMAGE_PIXELS = 25000000
    with Image.open(io.BytesIO(data)) as raw:
        fmt = "PNG" if ext == "png" else "JPEG"
        if (
            raw.format != fmt
            or raw.width * raw.height > 25000000
            or getattr(raw, "n_frames", 1) != 1
        ):
            raise Rejected("请核对图片格式、帧数及像素上限")
        orientation = raw.getexif().get(274, 1)
        img = ImageOps.exif_transpose(raw)
        if "A" in img.getbands() or "transparency" in img.info:
            alpha = img.convert("RGBA")
            img = Image.new("RGB", alpha.size, "white")
            img.paste(alpha, mask=alpha.getchannel("A"))
        img = img.convert("RGB")
        region = rectangle(1, (0, 0, 1, 1), 1, 1)
        if min(img.size) < 8:
            out.issue("OCR_AREA_SMALL", "图像区域过小，请放大原件核对", "BLOCK", region)
            return
        try:
            units = recognize(img, region, out)
        except (ImportError, OSError, RuntimeError):
            out.issue(
                "OCR_UNAVAILABLE",
                "图片文字识别暂不可用，请稍后恢复或补录",
                "BLOCK",
                region,
            )
            return
        for u in units:
            out.emit(
                u["kind"],
                u["text"],
                u["location"],
                **u["quality"],
                orientation=orientation,
            )


def recognize(img, region, out):
    from chat import bubbles
    from ocr import read_image

    units = read_image(img, region, out)
    if not units:
        out.issue("OCR_EMPTY", "图像中未识别到可靠文字，请人工核对", "BLOCK", region)
    else:
        bubbles(img, region, units, out)
        from structure import map_cells

        map_cells(img, region, units, out)
    return units
