import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import App from './App';

// A small in-memory stand-in for chrome.storage, so the popup can be tested outside Chrome.
function mockChromeStorage({ sync = {}, local = {} } = {}) {
  const area = (data) => ({
    data,
    get: jest.fn((keys, cb) => cb(Object.fromEntries(keys.map((k) => [k, data[k]])))),
    set: jest.fn((values, cb) => {
      Object.assign(data, values);
      if (cb) cb();
    }),
  });
  window.chrome = { storage: { sync: area({ ...sync }), local: area({ ...local }) } };
  return window.chrome.storage;
}

beforeEach(() => {
  window.alert = jest.fn();
});

afterEach(() => {
  delete window.chrome;
});

describe('first run: parental PIN setup', () => {
  test('asks a parent to create a PIN', async () => {
    mockChromeStorage();
    render(<App />);
    expect(await screen.findByText('Set up Parental PIN')).toBeInTheDocument();
  });

  test('rejects a PIN shorter than 4 digits', async () => {
    const storage = mockChromeStorage();
    render(<App />);
    fireEvent.change(await screen.findByPlaceholderText('Enter PIN (4+ digits)'), { target: { value: '12' } });
    fireEvent.change(screen.getByPlaceholderText('Confirm PIN'), { target: { value: '12' } });
    fireEvent.click(screen.getByText(/Set PIN & Continue/));

    expect(screen.getByText('PIN must be at least 4 digits')).toBeInTheDocument();
    expect(storage.sync.set).not.toHaveBeenCalled();
  });

  test('rejects PINs that do not match', async () => {
    mockChromeStorage();
    render(<App />);
    fireEvent.change(await screen.findByPlaceholderText('Enter PIN (4+ digits)'), { target: { value: '1234' } });
    fireEvent.change(screen.getByPlaceholderText('Confirm PIN'), { target: { value: '4321' } });
    fireEvent.click(screen.getByText(/Set PIN & Continue/));

    expect(screen.getByText('PINs do not match')).toBeInTheDocument();
  });

  test('saves a valid PIN and opens the dashboard', async () => {
    const storage = mockChromeStorage();
    render(<App />);
    fireEvent.change(await screen.findByPlaceholderText('Enter PIN (4+ digits)'), { target: { value: '2580' } });
    fireEvent.change(screen.getByPlaceholderText('Confirm PIN'), { target: { value: '2580' } });
    fireEvent.click(screen.getByText(/Set PIN & Continue/));

    expect(storage.sync.data).toMatchObject({ pin: '2580', setupComplete: true });
    expect(await screen.findByText(/You are Protected/)).toBeInTheDocument();
  });
});

describe('dashboard', () => {
  const setUp = (local = {}) =>
    mockChromeStorage({ sync: { pin: '2580', setupComplete: true }, local });

  test('shows the counters saved by the content script', async () => {
    setUp({ scannedCount: 42, blockedCount: 7, blockedVideos: 3 });
    render(<App />);
    expect(await screen.findByText('42')).toBeInTheDocument();
    expect(screen.getByText('7')).toBeInTheDocument();
    expect(screen.getByText('3')).toBeInTheDocument();
  });

  test('pausing needs the parent PIN — a wrong PIN keeps protection on', async () => {
    const storage = setUp();
    render(<App />);
    fireEvent.click(await screen.findByText(/Pause Protection/));
    expect(screen.getByText(/Parent PIN Required/)).toBeInTheDocument();

    fireEvent.change(screen.getByPlaceholderText('Enter PIN'), { target: { value: '0000' } });
    fireEvent.click(screen.getByText('Unlock'));

    expect(screen.getByText(/Incorrect PIN/)).toBeInTheDocument();
    expect(storage.local.data.protectionActive).toBeUndefined();
  });

  test('the correct PIN pauses protection', async () => {
    const storage = setUp();
    render(<App />);
    fireEvent.click(await screen.findByText(/Pause Protection/));
    fireEvent.change(screen.getByPlaceholderText('Enter PIN'), { target: { value: '2580' } });
    fireEvent.click(screen.getByText('Unlock'));

    expect(storage.local.data.protectionActive).toBe(false);
    expect(await screen.findByText(/PROTECTION PAUSED/)).toBeInTheDocument();
  });

  test('Cancel returns to the dashboard without pausing', async () => {
    const storage = setUp();
    render(<App />);
    fireEvent.click(await screen.findByText(/Pause Protection/));
    fireEvent.click(screen.getByText('Cancel'));

    expect(await screen.findByText(/You are Protected/)).toBeInTheDocument();
    expect(storage.local.set).not.toHaveBeenCalled();
  });

  test('protection can be turned back on without a PIN', async () => {
    const storage = setUp({ protectionActive: false });
    render(<App />);
    fireEvent.click(await screen.findByText(/Enable Protection/));

    await waitFor(() => expect(storage.local.data.protectionActive).toBe(true));
    expect(screen.getByText(/You are Protected/)).toBeInTheDocument();
  });
});
