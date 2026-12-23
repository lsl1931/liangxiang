from __future__ import annotations


def make_qr_svg(data: str) -> bytes:
    import qrcode
    import qrcode.image.svg

    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=10,
        border=2,
        image_factory=qrcode.image.svg.SvgPathFillImage,
    )
    qr.add_data(data)
    qr.make(fit=True)
    image = qr.make_image(fill_color="#17143a", back_color="white")
    return image.to_string(encoding="unicode").encode("utf-8")
