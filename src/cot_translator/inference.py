"""Marian CT2 inference shared by export validation and the lean CPU worker."""

from pathlib import Path


class Translator:
    def __init__(self, model_dir: Path, threads: int):
        if threads < 1:
            raise ValueError("intra_threads must be positive")
        import ctranslate2

        self.engine = ctranslate2.Translator(
            str(model_dir), device="cpu", compute_type="int8", inter_threads=1, intra_threads=threads
        )
        # Keep this import below the CT2 allocation for Windows peak measurements.
        import sentencepiece

        self.source = sentencepiece.SentencePieceProcessor(model_file=str(model_dir / "source.spm"))
        self.target = sentencepiece.SentencePieceProcessor(model_file=str(model_dir / "target.spm"))

    def translate(self, sentences: list[str], beam: int) -> list[str]:
        encoded = [self.source.encode(s, out_type=str) + ["</s>"] for s in sentences]
        eligible = [i for i, tokens in enumerate(encoded) if len(tokens) <= 512]
        outputs = [""] * len(sentences)
        if eligible:
            results = self.engine.translate_batch(
                [encoded[i] for i in eligible], beam_size=beam, max_input_length=512, max_decoding_length=511
            )
            for i, result in zip(eligible, results, strict=True):
                pieces = [t for t in result.hypotheses[0] if t not in ("</s>", "<pad>")]
                outputs[i] = self.target.decode(pieces)
        return outputs
