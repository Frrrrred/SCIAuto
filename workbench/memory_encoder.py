"""Read a query and project documents from stdin, output one compatible score per note."""
from itertools import islice
from pathlib import Path
import json
import sys


class Encoder:
    def __init__(self, directory):
        import onnxruntime as ort
        from tokenizers import Tokenizer
        self.tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=512)
        self.tokenizer.enable_padding()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        self.session = ort.InferenceSession(str(directory / "model_quantized.onnx"), options,
                                            providers=["CPUExecutionProvider"])

    def vectors(self, texts):
        import numpy as np
        tokens = self.tokenizer.encode_batch(texts)
        fields = {"input_ids":"ids", "attention_mask":"attention_mask", "token_type_ids":"type_ids"}
        inputs = {name:np.asarray([getattr(row, attr) for row in tokens], dtype=np.int64)
                  for name, attr in fields.items()}
        matrix = self.session.run(None, inputs)[0][:, 0]
        return matrix / np.linalg.norm(matrix, axis=1, keepdims=True)


def scores(query, documents, encoder):
    from memory_rank import candidates, stance
    direction = stance(query)
    result = [None] * len(documents)
    vector = encoder.vectors([query])[0]
    segments = ((i, part) for i, doc in enumerate(documents) for part in candidates(doc, direction))
    while batch := list(islice(segments, 16)):
        similarities = encoder.vectors([part for _, part in batch]) @ vector
        for (index, _), similarity in zip(batch, similarities):
            previous = result[index]
            result[index] = float(similarity) if previous is None else max(previous, float(similarity))
    return result


if __name__ == "__main__":
    sys.path.insert(0, "/engine")
    query, documents = json.load(sys.stdin)
    print(json.dumps(scores(query, documents, Encoder(Path("/engine/memory_weights"))), allow_nan=False))

