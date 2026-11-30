"""Encoder module.

Provides some helper methods for base 64 encoding.
"""

import base64
import binascii


def decode_base_64(text: str) -> str:
    """Decode a Base64 encoded string.

    :param text: Base64 encoded string to decode
    :return:  Decoded string
    """
    missing_padding = len(text) % 4
    if missing_padding:
        text += "=" * (4 - missing_padding)

    decoded = base64.urlsafe_b64decode(text)
    return decoded.decode("utf-8")


def encode_base_64(text: str, add_padding: bool = False) -> str:
    """Encode a string to Base64.

    :param text: String to encode
    :param add_padding: Whether to add padding to the encoded string
    :return: Base64 encoded string
    """
    encoded_bytes = base64.urlsafe_b64encode(text.encode("utf-8"))

    if not add_padding:
        encoded_bytes = encoded_bytes.rstrip(b"=")

    return encoded_bytes.decode("utf-8")


def is_base_64_encoded(value: str) -> bool:
    """Check if a string is Base64 encoded.

    :param value: String to check
    :return: True if the string is Base64 encoded, False otherwise
    """
    try:
        decoded = decode_base_64(value)
    except (binascii.Error, ValueError):
        return False

    add_padding = value.endswith("=")
    encoded = encode_base_64(decoded, add_padding)

    return encoded == value
