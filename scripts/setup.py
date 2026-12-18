"""生成或检查本机配置。不会查找上级目录中的配置。"""

import ipaddress
import secrets
import socket
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
HOME = ROOT / ".local"
ENV = HOME / "caseaxis.env"
TEMPLATE = dotenv_values(ROOT / ".env.example", interpolate=False)


def generate():
    HOME.mkdir(exist_ok=True, mode=0o700)
    if not ENV.exists():
        values = {key: value or secrets.token_hex(24) for key, value in TEMPLATE.items()}
        values["MASTER_KEY"] = Fernet.generate_key().decode()
        with ENV.open("x", encoding="ascii") as out:
            for key, value in values.items():
                print(key + "=" + value, file=out)
    key_path, cert_path = HOME / "localhost.key", HOME / "localhost.cer"
    if not key_path.exists() and not cert_path.exists():
        key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
        name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "CaseAxis localhost")])
        now = datetime.now(timezone.utc)
        cert = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5))
            .not_valid_after(now + timedelta(days=90))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(
                x509.SubjectAlternativeName(
                    [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
                ),
                critical=False,
            )
            .add_extension(
                x509.ExtendedKeyUsage([x509.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False
            )
            .sign(key, hashes.SHA256())
        )
        with key_path.open("xb") as out:
            out.write(
                key.private_bytes(
                    serialization.Encoding.PEM,
                    serialization.PrivateFormat.PKCS8,
                    serialization.NoEncryption(),
                )
            )
        cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    print("已准备本机配置及独立服务器证书，现有文件未覆盖。")


def check(env=ENV, home=HOME, services=False):
    cfg = dotenv_values(env, interpolate=False)
    missing = [key for key in TEMPLATE if not cfg.get(key)]
    if missing:
        raise SystemExit("请先执行 setup.py init，缺少配置 " + ", ".join(missing))
    try:
        Fernet(cfg["MASTER_KEY"])
    except Exception:
        raise SystemExit("MASTER_KEY 格式错误，请恢复原配置。") from None
    used = set()
    for name in TEMPLATE:
        if not name.endswith("_PORT"):
            continue
        port = cfg[name]
        if not port.isdecimal() or not 1024 <= int(port) <= 65535 or int(port) in used:
            raise SystemExit(name + " 端口无效或重复")
        used.add(int(port))
        if services and name not in ("WEB_PORT", "API_PORT"):
            continue
        with socket.socket() as sock:
            try:
                if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                sock.bind(("127.0.0.1", int(port)))
            except OSError:
                raise SystemExit(f"{name} 端口 {port} 被占用，请调整独立配置。") from None
    import ssl

    try:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(home / "localhost.cer", home / "localhost.key")
        cert = x509.load_pem_x509_certificate((home / "localhost.cer").read_bytes())
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        if ipaddress.ip_address("127.0.0.1") not in san.get_values_for_type(x509.IPAddress):
            raise ValueError
        now = datetime.now(timezone.utc)
        if not cert.not_valid_before_utc <= now < cert.not_valid_after_utc:
            raise SystemExit("证书已过期或本机时间异常，请核对系统时钟。")
        if sys.platform == "win32":
            trusted = any(
                c == cert.public_bytes(serialization.Encoding.DER)
                for c, _, _ in ssl.enum_certificates("ROOT")
            )
            if not trusted:
                raise SystemExit("服务器证书不受信任，请按 README 核对并导入本机证书。")
    except (ValueError, OSError, x509.ExtensionNotFound):
        raise SystemExit("证书或私钥缺失、不匹配或主机名有误，请检查 .local。") from None
    print("预检通过。本机时间", now.astimezone().isoformat(timespec="seconds"))


def intake():
    if not ENV.is_file():
        raise SystemExit("请先初始化案轴")
    if "INTAKE_PASSWORD" not in dotenv_values(ENV,interpolate=False):
        with ENV.open("a", encoding="ascii") as out:
            print("\nINTAKE_PASSWORD="+secrets.token_hex(24),file=out)


if __name__ == "__main__":
    if sys.argv[1:] == ["init"]:
        generate()
        intake()
    elif sys.argv[1:]==["intake"]:
        intake()
    else:
        check(services="--services-running" in sys.argv)
