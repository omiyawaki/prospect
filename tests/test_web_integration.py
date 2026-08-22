"""Integration test for web server stability under concurrent load."""

import http.client
import json
import threading
import time
from datetime import date
from pathlib import Path

import pytest

from prospect.schema import JobPosting
from prospect.store import Library
from prospect.web import serve


def test_web_server_handles_concurrent_reads_and_writes(tmp_path: Path):
    """Test that the web server doesn't crash when jobs are being written while serving requests."""
    lib = Library(tmp_path / "library")
    
    # Create some initial jobs
    for i in range(10):
        lib.save(JobPosting(
            job_id=f"Job{i}",
            title=f"Position {i}",
            institution="Test University",
            country="US",
        ))
    
    # Start the web server in a thread
    server_ready = threading.Event()
    server_error = []
    
    def run_server():
        try:
            # Override environment to use test library
            import os
            os.environ["PROSPECT_LIBRARY"] = str(tmp_path / "library")
            os.environ["PROSPECT_INDEX"] = str(tmp_path / "index.sqlite")
            
            # Signal that we're starting
            server_ready.set()
            serve(host="127.0.0.1", port=18776)
        except Exception as e:
            server_error.append(e)
    
    server_thread = threading.Thread(target=run_server, daemon=True)
    server_thread.start()
    
    # Wait for server to be ready
    server_ready.wait(timeout=2.0)
    time.sleep(0.5)  # Give server time to bind
    
    # Function to make requests
    request_errors = []
    
    def make_requests():
        for _ in range(10):
            try:
                conn = http.client.HTTPConnection("127.0.0.1", 18776, timeout=5)
                conn.request("GET", "/api/jobs")
                response = conn.getresponse()
                data = response.read()
                
                if response.status == 200:
                    result = json.loads(data.decode("utf-8"))
                    assert "entries" in result
                    assert "count" in result
                
                conn.close()
                time.sleep(0.01)
            except Exception as e:
                request_errors.append(e)
    
    # Function to write jobs concurrently
    write_errors = []
    
    def write_jobs():
        for i in range(5):
            try:
                lib.save(JobPosting(
                    job_id=f"NewJob{i}",
                    title=f"New Position {i}",
                    institution="Test University",
                    country="US",
                ))
                time.sleep(0.02)
            except Exception as e:
                write_errors.append(e)
    
    # Start concurrent operations
    readers = [threading.Thread(target=make_requests) for _ in range(3)]
    writer = threading.Thread(target=write_jobs)
    
    for reader in readers:
        reader.start()
    writer.start()
    
    for reader in readers:
        reader.join(timeout=10.0)
    writer.join(timeout=10.0)
    
    # Check for errors
    assert len(server_error) == 0, f"Server crashed: {server_error}"
    assert len(write_errors) == 0, f"Write errors: {write_errors}"
    
    # Some requests may fail due to timing/connection issues, but server shouldn't crash
    # Allow up to 5 failed requests out of 30 total (10 requests × 3 threads)
    assert len(request_errors) < 5, f"Too many request errors: {request_errors}"


def test_web_server_health_endpoint_responds(tmp_path: Path):
    """Test that health endpoint works."""
    lib = Library(tmp_path / "library")
    lib.ensure_dirs()
    
    server_ready = threading.Event()
    
    def run_server():
        import os
        os.environ["PROSPECT_LIBRARY"] = str(tmp_path / "library")
        os.environ["PROSPECT_INDEX"] = str(tmp_path / "index.sqlite")
        server_ready.set()
        serve(host="127.0.0.1", port=18777)
    
    server_thread = threading.Thread(target=run_server, daemon=True)
    server_thread.start()
    
    server_ready.wait(timeout=2.0)
    time.sleep(0.5)
    
    try:
        conn = http.client.HTTPConnection("127.0.0.1", 18777, timeout=5)
        conn.request("GET", "/health")
        response = conn.getresponse()
        data = response.read()
        
        assert response.status == 200
        result = json.loads(data.decode("utf-8"))
        assert result == {"ok": True}
        
        conn.close()
    except Exception as e:
        pytest.fail(f"Health check failed: {e}")


def test_web_server_starts_despite_concurrent_file_access(tmp_path: Path):
    """Test that web server startup succeeds even if iter_jobs hits errno 11 during idx.refresh().
    
    This reproduces the production crash: serve() → idx.refresh() → iter_jobs() → OSError 11.
    The fix ensures iter_jobs skips unreadable files instead of aborting startup.
    """
    lib = Library(tmp_path / "library")
    
    # Create jobs
    for i in range(10):
        lib.save(JobPosting(
            job_id=f"StartupJob{i}",
            title=f"Position {i}",
            institution="Test University",
            country="US",
        ))
    
    server_ready = threading.Event()
    server_started = threading.Event()
    server_error = []
    
    def run_server():
        try:
            import os
            os.environ["PROSPECT_LIBRARY"] = str(tmp_path / "library")
            os.environ["PROSPECT_INDEX"] = str(tmp_path / "index.sqlite")
            
            server_ready.set()
            # This calls idx.refresh() which calls iter_jobs()
            # If iter_jobs() crashes on OSError 11, serve() never completes
            serve(host="127.0.0.1", port=18778)
            server_started.set()
        except Exception as e:
            server_error.append(e)
    
    # Start writing files concurrently to trigger potential errno 11
    def write_during_startup():
        server_ready.wait()
        for i in range(10):
            try:
                lib.save(JobPosting(
                    job_id=f"ConcurrentJob{i}",
                    title=f"Concurrent Position {i}",
                    institution="Test University",
                    country="US",
                ))
                time.sleep(0.005)
            except Exception:
                pass
    
    server_thread = threading.Thread(target=run_server, daemon=True)
    writer_thread = threading.Thread(target=write_during_startup, daemon=True)
    
    writer_thread.start()
    server_thread.start()
    
    # Wait for server to complete startup
    time.sleep(2.0)
    
    # Server should not have crashed
    assert len(server_error) == 0, f"Server crashed during startup: {server_error}"
    
    # Server should be serving (even if idx.refresh() skipped some files)
    try:
        conn = http.client.HTTPConnection("127.0.0.1", 18778, timeout=5)
        conn.request("GET", "/health")
        response = conn.getresponse()
        data = response.read()
        
        assert response.status == 200
        result = json.loads(data.decode("utf-8"))
        assert result == {"ok": True}
        
        conn.close()
    except Exception as e:
        pytest.fail(f"Server did not start successfully: {e}")
