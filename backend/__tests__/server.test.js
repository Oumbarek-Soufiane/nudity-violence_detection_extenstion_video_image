// API tests for the SafeSurf image, video and text moderation server.
// Gemini, its File API and the file system are mocked, so no API key or video file is needed.

const mockGenerateContent = jest.fn();
const mockUploadFile = jest.fn();
const mockGetFile = jest.fn();

jest.mock('@google/generative-ai', () => ({
  GoogleGenerativeAI: jest.fn(() => ({
    getGenerativeModel: jest.fn(() => ({ generateContent: mockGenerateContent })),
  })),
}));
jest.mock('@google/generative-ai/server', () => ({
  GoogleAIFileManager: jest.fn(() => ({ uploadFile: mockUploadFile, getFile: mockGetFile })),
}));

const fs = require('fs');
const request = require('supertest');
const app = require('../server');

const asyncText = (text) => ({ response: Promise.resolve({ text: () => text }) });

beforeEach(() => {
  jest.clearAllMocks();
  jest.restoreAllMocks();
  jest.spyOn(console, 'log').mockImplementation(() => {});
  jest.spyOn(console, 'error').mockImplementation(() => {});
  jest.spyOn(process.stdout, 'write').mockImplementation(() => true);
});

describe('GET /api/health', () => {
  test('reports the server is running with an ISO timestamp', async () => {
    const res = await request(app).get('/api/health');
    expect(res.status).toBe(200);
    expect(res.body.status).toMatch(/running/);
    expect(new Date(res.body.timestamp).toISOString()).toBe(res.body.timestamp);
  });
});

describe('POST /api/analyze-image', () => {
  test('returns 400 without image data', async () => {
    const res = await request(app).post('/api/analyze-image').send({});
    expect(res.status).toBe(400);
    expect(mockGenerateContent).not.toHaveBeenCalled();
  });

  test('returns the category Gemini detected', async () => {
    mockGenerateContent.mockResolvedValueOnce(
      asyncText('```json\n{ "isSafe": false, "category": "violence", "reason": "weapon" }\n```')
    );
    const res = await request(app).post('/api/analyze-image').send({ image: 'aGVsbG8=' });

    expect(res.status).toBe(200);
    expect(res.body.result).toEqual({ isSafe: false, category: 'violence', reason: 'weapon' });
    const [, imagePart] = mockGenerateContent.mock.calls[0][0];
    expect(imagePart.inlineData.mimeType).toBe('image/jpeg');
  });

  test('returns 500 with details when Gemini fails', async () => {
    mockGenerateContent.mockRejectedValueOnce(new Error('quota exceeded'));
    const res = await request(app).post('/api/analyze-image').send({ image: 'aGVsbG8=' });
    expect(res.status).toBe(500);
    expect(res.body).toEqual({ error: 'Analysis failed', details: 'quota exceeded' });
  });
});

describe('POST /api/analyze-text', () => {
  const analyze = (text) => request(app).post('/api/analyze-text').send({ text });

  test('returns 400 without text', async () => {
    const res = await request(app).post('/api/analyze-text').send({});
    expect(res.status).toBe(400);
  });

  test('lets clean text through', async () => {
    const res = await analyze('What a lovely sunny day at the park');
    expect(res.body).toEqual({ flagged: false, severity: 'none', shouldBlock: false });
  });

  test('blocks severe words, whatever their case', async () => {
    const res = await analyze('He wanted to KILL the boss in the game');
    expect(res.body).toEqual({ flagged: true, severity: 'severe', shouldBlock: true });
  });

  test('flags moderate words without blocking', async () => {
    const res = await analyze('Oh damn, I missed the bus');
    expect(res.body).toEqual({ flagged: true, severity: 'none', shouldBlock: false });
  });

  test('ignores mild words', async () => {
    const res = await analyze('That was a dumb mistake');
    expect(res.body.flagged).toBe(false);
  });

  test('matches whole words only (no false positive inside "skill" or "Sussex")', async () => {
    const res = await analyze('Great skill shown in Sussex today');
    expect(res.body.flagged).toBe(false);
  });
});

describe('POST /api/analyze-full-video', () => {
  test('returns 404 when the video file is missing', async () => {
    jest.spyOn(fs, 'existsSync').mockReturnValue(false);
    const res = await request(app).post('/api/analyze-full-video');
    expect(res.status).toBe(404);
    expect(mockUploadFile).not.toHaveBeenCalled();
  });

  test('uploads the video, waits until ACTIVE, then returns the verdict', async () => {
    jest.useFakeTimers({ doNotFake: ['nextTick', 'setImmediate'] });
    jest.spyOn(fs, 'existsSync').mockReturnValue(true);
    mockUploadFile.mockResolvedValue({
      file: { name: 'files/abc', mimeType: 'video/mp4', uri: 'https://gemini/files/abc' },
    });
    mockGetFile
      .mockResolvedValueOnce({ state: 'PROCESSING' })
      .mockResolvedValueOnce({ state: 'ACTIVE' });
    mockGenerateContent.mockResolvedValueOnce({
      response: { text: () => '{ "flagged": true, "reason": "punch", "severity": "high" }' },
    });

    const pending = request(app).post('/api/analyze-full-video').then((r) => r);
    // Let the polling loop reach its 2-second wait, then skip it.
    for (let i = 0; i < 20 && mockGetFile.mock.calls.length < 2; i++) {
      await jest.advanceTimersByTimeAsync(2000);
    }
    const res = await pending;
    jest.useRealTimers();

    expect(res.status).toBe(200);
    expect(res.body).toEqual({ flagged: true, reason: 'punch', severity: 'high' });
    expect(mockGetFile).toHaveBeenCalledTimes(2);
    const [videoPart] = mockGenerateContent.mock.calls[0][0];
    expect(videoPart.fileData).toEqual({ mimeType: 'video/mp4', fileUri: 'https://gemini/files/abc' });
  });

  test('returns 500 when Gemini fails to process the video', async () => {
    jest.spyOn(fs, 'existsSync').mockReturnValue(true);
    mockUploadFile.mockResolvedValue({ file: { name: 'files/abc' } });
    mockGetFile.mockResolvedValueOnce({ state: 'FAILED' });

    const res = await request(app).post('/api/analyze-full-video');
    expect(res.status).toBe(500);
    expect(res.body).toEqual({ error: 'Video processing failed.' });
    expect(mockGenerateContent).not.toHaveBeenCalled();
  });
});
