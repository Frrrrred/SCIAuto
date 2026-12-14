"""Initialize a typed data.frame in the task's pinned, offline Jupyter R kernel."""
import base64
import hashlib
import json
from pathlib import Path

from . import python_analysis

IMAGE="sha256:742a8f33a5a3766adf932c2c963834a1a3ff7e73043ab577c08f008583634123"
PROFILE=hashlib.sha256(Path(__file__).read_bytes()+python_analysis.DRIVER.encode()).hexdigest()

PREPARE=r"""{
  payload <- jsonlite::fromJSON(rawToChar(jsonlite::base64_dec("ENCODED_DATA")), simplifyVector=FALSE)
  fields <- as.character(unlist(payload[[1]], use.names=FALSE))
  row_ids <- as.integer(unlist(payload[[2]], use.names=FALSE))
  source_info <- payload[[4]]
  make_column <- function(i) {
    text <- identical(payload[[5]][[i]], "string")
    missing <- if (text) NA_character_ else NA_real_
    vapply(payload[[3]], function(observation) {
      value <- observation[[i]]
      if (is.null(value)) return(missing)
      if (text) as.character(value) else as.double(value)
    }, missing, USE.NAMES=FALSE)
  }
  data <- setNames(lapply(seq_along(fields),make_column),fields)
  rows <- as.data.frame(data, stringsAsFactors=FALSE, optional=TRUE)
  rm(payload, data, make_column)
  cat(jsonlite::toJSON(list(r=R.version.string, packages=list(
    IRkernel=as.character(packageVersion("IRkernel")), jsonlite=as.character(packageVersion("jsonlite"))
  )), auto_unbox=TRUE))
}"""


def run(data,code,guard):
    encoded=base64.b64encode(json.dumps(data,ensure_ascii=False,allow_nan=False).encode()).decode("ascii")
    request=dict(kernel="ir",setup=PREPARE.replace("ENCODED_DATA",encoded),code=code)
    return python_analysis.execute_kernel(request,guard,IMAGE)
