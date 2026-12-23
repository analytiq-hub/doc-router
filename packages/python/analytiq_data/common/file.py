import os
import subprocess
import tempfile
import logging
import platform

import analytiq_data as ad
from filelock import FileLock

# Use a lock file in /tmp so all processes (tests and app) share it
LIBREOFFICE_LOCK_PATH = "/tmp/libreoffice.lock"
libreoffice_filelock = FileLock(LIBREOFFICE_LOCK_PATH)

logger = logging.getLogger(__name__)

def get_libreoffice_cmd():
    """Get the correct LibreOffice command based on the operating system"""
    if platform.system() == "Darwin":  # macOS
        return "/Applications/LibreOffice.app/Contents/MacOS/soffice"
    else:  # Linux and other Unix-like systems
        return "libreoffice"

async def get_file_async(analytiq_client, file_name: str) -> dict:
    """
    Get the file asynchronously
    
    Args:
        analytiq_client: AnalytiqClient
            The analytiq client
        file_name : str
            file name

    Returns:
        dict
            file dataset metadata    
    """
    return await ad.blobstore.read_blob(analytiq_client, "files", file_name)

async def save_file_async(
    analytiq_client,
    file_name: str,
    blob: bytes,
    metadata: dict,
    *,
    team_id: str | None = None,
    doc_id: str | None = None,
):
    """
    Save the file asynchronously
    
    Args:
        analytiq_client: AnalytiqClient
            The analytiq client
        file_name : str
            file name
        blob : bytes
            file blob
        metadata : dict
            file metadata
        team_id, doc_id:
            the document's team and id; found from the ``docs`` row when not given (a new
            document's files are saved before its row, so its upload passes them)
    """
    await ad.blobstore.write_blob(
        analytiq_client, "files", file_name, blob, metadata, team_id=team_id, doc_id=doc_id
    )
    logger.debug(f"File {file_name} has been saved.")

async def delete_file_async(analytiq_client, file_name:str):
    """
    Delete the file asynchronously

    Args:
        analytiq_client: AnalytiqClient
            The analytiq client
        file_name : str
            File name
    """
    await ad.blobstore.remove_blob(analytiq_client, "files", file_name)
    logger.debug(f"File {file_name} has been deleted.")

async def download_file_async(analytiq_client, file_name: str, output_path: str):
    """
    Download the file asynchronously

    Args:
        analytiq_client: AnalytiqClient
            The analytiq client
        file_name: str
            File name
        output_path: str
            Output path
    """
    file = await get_file_async(analytiq_client, file_name)
    with open(output_path, "wb") as f:
        f.write(file["blob"])


def convert_to_pdf(blob: bytes, ext: str) -> bytes:
    with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as input_file:
        input_file.write(blob)
        input_file.flush()
        input_path = input_file.name

    output_path = input_path.replace(ext, ".pdf")
    
    with libreoffice_filelock:
        subprocess.run([
            get_libreoffice_cmd(),
            "--headless",
            "--convert-to", "pdf",
            "--outdir", os.path.dirname(input_path),
            input_path
        ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    with open(output_path, "rb") as f:
        pdf_blob = f.read()

    os.remove(input_path)
    os.remove(output_path)
    return pdf_blob