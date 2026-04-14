"""PDF repair pipeline with escalated recovery strategies."""
from __future__ import annotations

import logging
import re
import zlib
from dataclasses import dataclass, field
from enum import Enum, auto
from pathlib import Path
from typing import Literal

import pikepdf

log = logging.getLogger("pdfeditor.pipeline")


class PageStatus(Enum):
    CLEAN = "clean"
    REPAIRED = "repaired"
    IMAGE_RESCUE = "image_rescue"
    OCR = "ocr"
    UNRECOVERABLE = "unrecoverable"


@dataclass
class RepairResult:
    """Result of attempting to open and repair a PDF."""

    pdf: pikepdf.Pdf | None = None
    success: bool = False
    encrypted: bool = False
    needs_password: bool = False
    repair_method: str = "none"
    warnings: list[str] = field(default_factory=list)
    page_status: dict[int, PageStatus] = field(default_factory=dict)


class RepairPipeline:
    """Implements the multi-stage PDF repair pipeline from the plan."""

    def open(self, path: str | Path, password: str = "") -> RepairResult:
        """Full open pipeline: attempt normal open, then escalated repairs."""
        path = Path(path)
        result = RepairResult()

        file_size_mb = path.stat().st_size / 1e6
        log.info("Opening %s (%.1f MB)", path.name, file_size_mb)

        # Step 1: Normal open with recover=True
        pdf = self._try_open(path, password, recover=True)
        if pdf is not None:
            result.pdf = pdf
            result.success = True
            result.repair_method = "recover"
            log.info("pikepdf.open succeeded with recover=True")
            return result

        # Step 2: Escalated repair attempts
        # 2a: ignore_xref_streams
        pdf = self._try_open(path, password, recover=True, ignore_xref_streams=True)
        if pdf is not None:
            result.pdf = pdf
            result.success = True
            result.repair_method = "ignore_xref_streams"
            result.warnings.append("xref streams were ignored during repair")
            log.warning("Opened with ignore_xref_streams=True")
            return result

        # 2b: Scan for %%EOF and try opening from last valid offset
        pdf = self._try_eof_scan(path, password)
        if pdf is not None:
            result.pdf = pdf
            result.success = True
            result.repair_method = "eof_scan"
            result.warnings.append("File was truncated; opened from last valid %%EOF marker")
            log.warning("Opened via %%EOF scan")
            return result

        # 2c: Binary-level stream rescue
        pdf = self._try_binary_rescue(path)
        if pdf is not None:
            result.pdf = pdf
            result.success = True
            result.repair_method = "binary_rescue"
            result.warnings.append("File was catastrophically damaged; content recovered from raw streams")
            log.warning("Opened via binary stream rescue")
            return result

        # All failed
        log.error("All repair strategies failed for %s", path.name)
        result.warnings.append("File could not be recovered by any repair strategy")
        return result

    def open_encrypted(self, path: str | Path, password: str) -> RepairResult:
        """Attempt to open an encrypted PDF with the given password."""
        return self.open(path, password=password)

    def check_encryption(self, path: str | Path) -> tuple[bool, bool]:
        """Check if a PDF is encrypted and whether it needs a password.

        Returns (is_encrypted, needs_password).
        """
        path = Path(path)
        try:
            pdf = pikepdf.open(str(path))
            pdf.close()
            return (False, False)
        except pikepdf.PasswordError:
            # Try empty password
            try:
                pdf = pikepdf.open(str(path), password="")
                pdf.close()
                return (True, False)
            except pikepdf.PasswordError:
                return (True, True)
        except Exception:
            return (False, False)

    # -- internal strategies --

    def _try_open(
        self,
        path: Path,
        password: str = "",
        recover: bool = True,
        ignore_xref_streams: bool = False,
    ) -> pikepdf.Pdf | None:
        try:
            kwargs: dict = {"filename_or_stream": str(path)}
            if password:
                kwargs["password"] = password
            # pikepdf.open supports recover and suppress_warnings
            pdf = pikepdf.open(**kwargs)
            return pdf
        except pikepdf.PasswordError:
            log.info("File is encrypted, password required")
            return None
        except Exception as exc:
            log.debug("Open attempt failed: %s", exc)
            return None

    def _try_eof_scan(self, path: Path, password: str = "") -> pikepdf.Pdf | None:
        """Scan file bytes for %%EOF markers and try opening from the last valid one."""
        try:
            raw = path.read_bytes()
        except Exception:
            return None

        # Find all %%EOF positions
        eof_positions = [m.end() for m in re.finditer(rb'%%EOF', raw)]
        if not eof_positions:
            log.debug("No %%EOF markers found")
            return None

        # Try from each %%EOF position, starting from the last
        for eof_pos in reversed(eof_positions):
            truncated = raw[:eof_pos]
            try:
                pdf = pikepdf.open(truncated)
                if password:
                    # Re-open with password if needed
                    pdf.close()
                    pdf = pikepdf.open(truncated, password=password)
                return pdf
            except Exception:
                continue

        return None

    def _try_binary_rescue(self, path: Path) -> pikepdf.Pdf | None:
        """Extract raw streams from a structurally broken PDF and reconstruct."""
        try:
            raw = path.read_bytes()
        except Exception:
            return None

        rescued_streams = rescue_streams(raw)
        if not rescued_streams:
            log.debug("No streams recovered from binary rescue")
            return None

        # Try to find image streams and build a minimal PDF from them
        images = []
        for obj_num, data in rescued_streams:
            img = _detect_image(data)
            if img is not None:
                images.append(img)

        if not images:
            log.debug("Binary rescue found %d streams but no usable images", len(rescued_streams))
            return None

        # Build a new PDF with rescued images as pages
        try:
            from PIL import Image
            import io

            new_pdf = pikepdf.Pdf.new()
            for img_data in images:
                pil_img = Image.open(io.BytesIO(img_data))
                # Convert to RGB if needed
                if pil_img.mode != "RGB":
                    pil_img = pil_img.convert("RGB")
                # Save as a temporary PDF page
                buf = io.BytesIO()
                pil_img.save(buf, format="PDF")
                buf.seek(0)
                tmp_pdf = pikepdf.open(buf)
                new_pdf.pages.extend(tmp_pdf.pages)

            log.info("Binary rescue recovered %d image pages", len(images))
            return new_pdf
        except Exception as exc:
            log.debug("Failed to build PDF from rescued images: %s", exc)
            return None


def rescue_streams(raw_bytes: bytes) -> list[tuple[int, bytes]]:
    """Extract raw content streams from a structurally broken PDF."""
    results = []
    for match in re.finditer(
        rb'(\d+)\s+(\d+)\s+obj.*?stream\r?\n(.*?)endstream',
        raw_bytes,
        re.DOTALL,
    ):
        obj_num = int(match.group(1))
        stream_data = match.group(3)

        # Try multiple decompression strategies
        for wbits in [15, -15, 31, 0]:
            try:
                if wbits == 0:
                    decompressed = stream_data
                else:
                    decompressed = zlib.decompress(stream_data, wbits)
                results.append((obj_num, decompressed))
                break
            except zlib.error:
                continue
        else:
            results.append((obj_num, stream_data))

    return results


def _detect_image(data: bytes) -> bytes | None:
    """Check if data starts with a known image magic number."""
    if data[:2] == b'\xff\xd8':  # JPEG
        return data
    if data[:4] == b'\x89PNG':  # PNG
        return data
    if data[:4] in (b'II\x2a\x00', b'MM\x00\x2a'):  # TIFF
        return data
    return None
