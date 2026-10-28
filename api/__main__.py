"""Lance l'API et le front : python -m api [--port 8042] [--hote 127.0.0.1]."""

import argparse

import uvicorn


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m api", description=__doc__)
    parser.add_argument("--hote", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8042)
    parser.add_argument("--recharger", action="store_true", help="recharge le code modifié (développement)")
    parser.add_argument("--derriere-proxy", action="store_true",
                        help="en production derrière Apache : fait confiance aux en-têtes X-Forwarded-* du proxy local")
    args = parser.parse_args()
    uvicorn.run("api.app:app", host=args.hote, port=args.port, reload=args.recharger,
                proxy_headers=args.derriere_proxy, forwarded_allow_ips="127.0.0.1",
                server_header=False)


if __name__ == "__main__":
    main()
