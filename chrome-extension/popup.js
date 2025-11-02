document.addEventListener('DOMContentLoaded', function() {
  const urlInput = document.getElementById('urlInput');
  const downloadBtn = document.getElementById('downloadBtn');
  const statusEl = document.getElementById('status');
  const progressContainer = document.getElementById('progress-container');
  const progressBar = document.getElementById('progress-bar');
  const downloadCountEl = document.getElementById('download-count');

  const API_BASE_URL = 'https://yt.dekimdev.ru';

  initializePopup();

  function initializePopup() {
    fetchStats();
    prefillUrl();
    downloadBtn.addEventListener('click', handleDownload);
  }

  function fetchStats() {
    fetch(`${API_BASE_URL}/stats`)
      .then(response => {
          if (!response.ok) throw new Error('Server not reachable');
          return response.json();
      })
      .then(data => {
        downloadCountEl.textContent = data.downloads || 0;
      })
      .catch(error => {
        console.error('Error fetching stats:', error);
        downloadCountEl.textContent = 'N/A';
      });
  }

  function prefillUrl() {
    chrome.tabs.query({ active: true, currentWindow: true }, function(tabs) {
      const currentTab = tabs[0];
      if (currentTab && currentTab.url && currentTab.url.includes('youtube.com/watch')) {
        urlInput.value = currentTab.url;
      }
    });
  }

  async function handleDownload() {
    const url = urlInput.value;
    if (!url) {
      statusEl.textContent = 'Please enter a URL.';
      return;
    }

    statusEl.textContent = 'Fetching video info...';
    progressContainer.style.display = 'none';
    downloadBtn.disabled = true;

    try {
      const infoResponse = await fetch(`${API_BASE_URL}/video-info?url=${encodeURIComponent(url)}`);
      if (!infoResponse.ok) {
        const errorData = await infoResponse.json().catch(() => ({ detail: 'Failed to get video info' }));
        throw new Error(errorData.detail);
      }
      const videoInfo = await infoResponse.json();

      if (videoInfo.size_limit_exceeded) {
          throw new Error(`File is too large: ${videoInfo.filesize_gb.toFixed(2)} GB. Limit is 1.9 GB.`);
      }

      const downloadUrl = `${API_BASE_URL}/stream/${videoInfo.video_id}`;
      const filename = (videoInfo.title.replace(/[^a-zA-Z0-9\s]/g, '') || videoInfo.video_id).replace(/\s+/g, '_') + '.mp4';

      statusEl.textContent = 'Starting download...';
      progressContainer.style.display = 'block';
      updateProgressBar(0);

      chrome.downloads.download({ url: downloadUrl, filename: filename }, (downloadId) => {
        if (chrome.runtime.lastError) {
            throw new Error(chrome.runtime.lastError.message);
        }

        const interval = setInterval(() => {
          chrome.downloads.search({ id: downloadId }, (results) => {
            if (results && results.length > 0) {
              const item = results[0];
              if (item.state === 'in_progress') {
                if (item.totalBytes > 0) {
                  const progress = Math.round((item.bytesReceived / item.totalBytes) * 100);
                  updateProgressBar(progress);
                  statusEl.textContent = `Downloading... (${(item.bytesReceived / 1024 / 1024).toFixed(2)} / ${(item.totalBytes / 1024 / 1024).toFixed(2)} MB)`;
                }
              } else if (item.state === 'complete') {
                clearInterval(interval);
                statusEl.textContent = 'Download complete!';
                updateProgressBar(100);
                incrementDownloadCount();
                downloadBtn.disabled = false;
              } else if (item.state === 'interrupted') {
                clearInterval(interval);
                statusEl.textContent = `Download interrupted. Reason: ${item.error || 'Unknown'}`;
                downloadBtn.disabled = false;
              }
            } else {
                clearInterval(interval);
                statusEl.textContent = 'Download cancelled or failed.';
                downloadBtn.disabled = false;
            }
          });
        }, 500);
      });

    } catch (error) {
      console.error('Download error:', error);
      statusEl.textContent = `Error: ${error.message}`;
      downloadBtn.disabled = false;
    }
  }

  function updateProgressBar(progress) {
    progressBar.style.width = `${progress}%`;
    progressBar.textContent = `${progress}%`;
  }

  async function incrementDownloadCount() {
    try {
      await fetch(`${API_BASE_URL}/stats/increment-download`, { method: 'POST' });
      fetchStats();
    } catch (error) {
      console.error('Failed to increment download count:', error);
    }
  }
});
