"""Application entrypoint when called from the CLI."""

import sys

from genbook.cli import create_parser


def main(argv: list[str] | None = None) -> int:
    """Parse command line arguments and execute the corresponding application logic.

    Args:
        argv: Command line arguments passed to the application.

    Returns:
        The application exit code.
    """

    parser = create_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
