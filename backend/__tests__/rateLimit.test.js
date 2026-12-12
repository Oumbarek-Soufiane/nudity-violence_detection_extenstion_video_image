// The image endpoint allows 30 requests per minute per client.
// This file gets a fresh copy of the server, so the counter starts at zero.

jest.mock('@google/generative-ai', () => ({
  GoogleGenerativeAI: jest.fn(() => ({
    getGenerativeModel: jest.fn(() => ({
      generateContent: jest.fn().mockResolvedValue({
        response: Promise.resolve({ text: () => '{ "isSafe": true, "category": "safe", "reason": "" }' }),
      }),
    })),
  })),
}));
jest.mock('@google/generative-ai/server', () => ({ GoogleAIFileManager: jest.fn(() => ({})) }));

const request = require('supertest');
const app = require('../server');

test('the 31st image request within a minute is refused with 429', async () => {
  for (let i = 0; i < 30; i++) {
    const ok = await request(app).post('/api/analyze-image').send({ image: 'aGVsbG8=' });
    expect(ok.status).toBe(200);
  }
  const blocked = await request(app).post('/api/analyze-image').send({ image: 'aGVsbG8=' });
  expect(blocked.status).toBe(429);
  expect(blocked.body.error).toMatch(/rate limit/i);
});

test('the limit resets after one minute', async () => {
  const realNow = Date.now;
  Date.now = () => realNow() + 61_000;
  try {
    const res = await request(app).post('/api/analyze-image').send({ image: 'aGVsbG8=' });
    expect(res.status).toBe(200);
  } finally {
    Date.now = realNow;
  }
});
