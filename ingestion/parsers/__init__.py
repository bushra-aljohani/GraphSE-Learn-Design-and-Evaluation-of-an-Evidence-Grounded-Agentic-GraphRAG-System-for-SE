from . import landingai_parser, llamaparse_parser, pymupdf_parser
REGISTRY = {'pymupdf': pymupdf_parser, 'llamaparse': llamaparse_parser, 'landingai': landingai_parser}
