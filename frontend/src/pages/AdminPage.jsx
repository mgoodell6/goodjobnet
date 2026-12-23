import { useNavigate } from 'react-router-dom';
import { useState, useEffect, useRef } from 'react';
import { FaShieldAlt, FaUser, FaBriefcase, FaUserTie, FaSync, FaCloudDownloadAlt, FaExternalLinkAlt, FaMapMarkedAlt, FaClone, FaTimes, FaEnvelopeOpenText } from 'react-icons/fa';

const ADMIN_ACTION_SUMMARIES = {
  updateJobSeekerInfo: {
    title: 'Update JobBank & Phone Verification jobSeeker information',
    summary: 'Matches each employer\'s Available Jobs against job seekers\' Desired Job Types and updates the "Number of Job Seekers looking for this type of employment" column in both the Master JobBank and Phone Verification spreadsheets.',
    inputs: [
      {
        name: 'JobSeeker_SharePoint_export.csv',
        location: 'Google Sheet ID: 1Yq9ajooDooK2WiSlSc71Ki61c5EOW-T1vg8qI2dBd_k',
      },
      {
        name: 'GoodJobNet JobSeekers Export (Sheet1)',
        location: 'Google Sheet ID: 1khmTUewP3EJremrR388R4-rjLZ8ej0RcnGyCfLFYpuY',
      },
      {
        name: 'Master JobBank (tab: Destinations)',
        location: 'Google Sheet ID: 1NxDQTta3xvch5jn_j-DpWvGg0zRfJhpGnLv9rFQxw6I',
      },
      {
        name: 'Phone Verification List (Sheet1)',
        location: 'Google Sheet ID: 1aUTms82Rgci168ATaD7XcyU1SFUjjnq4HxamxRJtFQw',
      },
    ],
    outputs: [
      {
        name: 'Master JobBank ("Number of Job Seekers looking for this type of employment" column)',
        location: 'Google Sheet ID: 1NxDQTta3xvch5jn_j-DpWvGg0zRfJhpGnLv9rFQxw6I (tab: Destinations)',
      },
      {
        name: 'Phone Verification List ("Number of Job Seekers looking for this type of employment" column)',
        location: 'Google Sheet ID: 1aUTms82Rgci168ATaD7XcyU1SFUjjnq4HxamxRJtFQw (Sheet1)',
      },
    ],
    confirmLabel: 'Run Update',
  },
  exportJSearchJobs: {
    title: 'Export Jobs (JSearch & Featured Companies)',
    summary: 'Reads job types, search city/area, and optional target companies, queries JSearch (RapidAPI), Adzuna, and featured company career sites (e.g., Walmart, Publix, McDonalds), skips duplicates, and appends new job postings.',
    inputs: [
      {
        name: 'JSearch Config & Existing Postings (tabs: "JobTypes to Search", "Companies to Search", "Job_Postings")',
        location: 'Google Sheet ID: 1vyLxy_biwu0eKclIupvoXa71dolrw7_faHDDiLbozxw',
      },
      {
        name: 'Master JobBank (duplicate check)',
        location: 'Google Sheet ID: 1NxDQTta3xvch5jn_j-DpWvGg0zRfJhpGnLv9rFQxw6I',
      },
    ],
    outputs: [
      {
        name: 'Job_Postings worksheet (appends new job postings)',
        location: 'Google Sheet ID: 1vyLxy_biwu0eKclIupvoXa71dolrw7_faHDDiLbozxw (tab: Job_Postings)',
      },
    ],
    confirmLabel: 'Run Export',
  },
  syncJobSeekersCsv: {
    title: 'Import JobSeeker CSV to Google Drive',
    summary: 'Prompts you to select a local CSV file (e.g., JobSeekerList.csv or SharePoint export) from your computer, translates the job seeker records, and updates the GoodJobNet JobSeekers Export Google Sheet.',
    inputs: [
      {
        name: 'Local CSV File (selected from your computer)',
        location: 'File picker prompt (.csv)',
      },
    ],
    outputs: [
      {
        name: 'GoodJobNet JobSeekers Export (clears & overwrites Sheet1)',
        location: 'Google Sheet ID: 1khmTUewP3EJremrR388R4-rjLZ8ej0RcnGyCfLFYpuY',
      },
    ],
    confirmLabel: 'Select File & Import',
  },
  extractEmailJobs: {
    title: 'Extract & Stage Jobs from Coach Emails',
    summary: 'Downloads the compiled coach emails Word document from Google Drive, extracts structured job postings using DeepInfra LLM, resolves City/ZIP (marking remote jobs under Special Considerations as "Remote"), deduplicates across emails, and writes staged rows for review.',
    inputs: [
      {
        name: 'Combined_Job_emails.docx',
        location: 'Google Drive File ID: 1Hc-dRoQtzFILVlT0P9FdjYy8-M2pT-Ou',
      },
    ],
    outputs: [
      {
        name: 'email_job_extraction (Sheet1)',
        location: 'Google Sheet ID: 13TwWdn8CiQraujoVddsalVC5uTuP84xAe-jixsj0KVo',
      },
    ],
    confirmLabel: 'Run Staging Extraction',
  },
};

function AdminPage({ user }) {
  const navigate = useNavigate();

  const [stats, setStats] = useState({
    new_jobs_url: '#',
    new_seekers_url: '#'
  });

  const [updating, setUpdating] = useState(false);
  const [updateStatus, setUpdateStatus] = useState(null);
  const [exporting, setExporting] = useState(false);
  const [exportStatus, setExportStatus] = useState(null);
  const [syncingCsv, setSyncingCsv] = useState(false);
  const [syncCsvStatus, setSyncCsvStatus] = useState(null);
  const [updatingMap, setUpdatingMap] = useState(false);
  const [mapStatus, setMapStatus] = useState(null);
  const [detectingDups, setDetectingDups] = useState(false);
  const [dupStatus, setDupStatus] = useState(null);
  const [extractingEmails, setExtractingEmails] = useState(false);
  const [emailExtractStatus, setEmailExtractStatus] = useState(null);
  const [pendingAction, setPendingAction] = useState(null);
  const csvFileInputRef = useRef(null);

  useEffect(() => {
    if (!pendingAction) return;
    const onKeyDown = (e) => {
      if (e.key === 'Escape') setPendingAction(null);
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [pendingAction]);

  useEffect(() => {
    fetch('/api/dashboard-stats')
      .then(res => res.json())
      .then(data => {
        if (data.success) {
          setStats({
            new_jobs_url: data.new_jobs_url || '#',
            new_seekers_url: data.new_seekers_url || '#'
          });
        }
      })
      .catch(err => {
        console.error('Error fetching dashboard stats for admin page:', err);
      });
  }, []);

  const handleUpdateJobSeekerInfo = () => {
    setUpdating(true);
    setUpdateStatus(null);
    setExportStatus(null);
    setSyncCsvStatus(null);
    setMapStatus(null);
    setDupStatus(null);
    setEmailExtractStatus(null);
    fetch('/api/update-jobseeker-info', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json'
      }
    })
      .then(res => res.json())
      .then(data => {
        setUpdating(false);
        if (data.success) {
          setUpdateStatus({ success: true, message: data.message });
        } else {
          setUpdateStatus({ success: false, message: data.error || 'Failed to update.' });
        }
      })
      .catch(err => {
        setUpdating(false);
        setUpdateStatus({ success: false, message: 'Network error occurred.' });
        console.error('Error updating jobseeker info:', err);
      });
  };

  const handleExportJSearchJobs = () => {
    setExporting(true);
    setExportStatus(null);
    setUpdateStatus(null);
    setSyncCsvStatus(null);
    setMapStatus(null);
    setDupStatus(null);
    fetch('/api/export-jsearch-jobs', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json'
      }
    })
      .then(res => res.json())
      .then(data => {
        setExporting(false);
        if (data.success) {
          setExportStatus({
            success: true,
            message: data.message,
            warning: data.warning,
            jsearch_limit_exceeded: data.jsearch_limit_exceeded,
            url: data.url,
            count: data.count
          });
        } else {
          setExportStatus({
            success: false,
            message: (data.error || 'Failed to export JSearch jobs.') + (data.details ? ` (${data.details})` : ''),
            warning: data.warning,
            jsearch_limit_exceeded: data.jsearch_limit_exceeded,
            url: data.url
          });
        }
      })
      .catch(err => {
        setExporting(false);
        setExportStatus({ success: false, message: 'Network error occurred exporting jobs.' });
        console.error('Error exporting JSearch jobs:', err);
      });
  };

  const handleSyncJobSeekersCsv = () => {
    if (csvFileInputRef.current) {
      csvFileInputRef.current.value = '';
      csvFileInputRef.current.click();
    }
  };

  const handleCsvFileSelected = (e) => {
    const file = e.target.files && e.target.files[0];
    if (!file) return;

    setSyncingCsv(true);
    setSyncCsvStatus(null);
    setUpdateStatus(null);
    setExportStatus(null);
    setMapStatus(null);
    setDupStatus(null);

    const formData = new FormData();
    formData.append('file', file);

    fetch('/api/sync-jobseekers-csv-to-drive', {
      method: 'POST',
      body: formData
    })
      .then(res => res.json())
      .then(data => {
        setSyncingCsv(false);
        if (data.success) {
          setSyncCsvStatus({ success: true, message: data.message, url: data.url });
        } else {
          setSyncCsvStatus({
            success: false,
            message: (data.error || 'Failed to import JobSeeker CSV.') + (data.details ? ` (${data.details})` : '')
          });
        }
      })
      .catch(err => {
        setSyncingCsv(false);
        setSyncCsvStatus({ success: false, message: 'Network error occurred while importing JobSeeker CSV.' });
        console.error('Error importing JobSeeker CSV:', err);
      });
  };

  const handleUpdateHotJobsMap = () => {
    setUpdatingMap(true);
    setMapStatus(null);
    setUpdateStatus(null);
    setExportStatus(null);
    setSyncCsvStatus(null);
    setDupStatus(null);

    fetch('/api/update-hot-jobs-map', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json'
      }
    })
      .then(res => res.json())
      .then(data => {
        setUpdatingMap(false);
        if (data.success) {
          setMapStatus({
            success: true,
            message: data.message,
            url: data.url,
            count: data.count
          });
        } else {
          setMapStatus({
            success: false,
            message: (data.error || 'Failed to update HotJobsMapFile.') + (data.details ? ` (${data.details})` : ''),
            url: data.url
          });
        }
      })
      .catch(err => {
        setUpdatingMap(false);
        setMapStatus({ success: false, message: 'Network error occurred while updating HotJobsMapFile.' });
        console.error('Error updating HotJobsMapFile:', err);
      });
  };

  const handleExtractEmailJobs = () => {
    setExtractingEmails(true);
    setEmailExtractStatus(null);
    setUpdateStatus(null);
    setExportStatus(null);
    setSyncCsvStatus(null);
    setMapStatus(null);
    setDupStatus(null);

    fetch('/api/extract-email-jobs', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json'
      }
    })
      .then(res => res.json())
      .then(data => {
        setExtractingEmails(false);
        if (data.success) {
          setEmailExtractStatus({
            success: true,
            message: data.message,
            url: data.url,
            rows: data.rows || []
          });
        } else {
          setEmailExtractStatus({
            success: false,
            message: (data.error || 'Failed to extract jobs from email document.') + (data.details ? ` (${data.details})` : '')
          });
        }
      })
      .catch(err => {
        setExtractingEmails(false);
        setEmailExtractStatus({ success: false, message: 'Network error occurred while extracting email jobs.' });
        console.error('Error extracting email jobs:', err);
      });
  };

  const handleDetectJobBankDuplicates = () => {
    setDetectingDups(true);
    setDupStatus(null);
    setUpdateStatus(null);
    setExportStatus(null);
    setSyncCsvStatus(null);
    setMapStatus(null);

    fetch('/api/detect-jobbank-duplicates', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json'
      }
    })
      .then(res => res.json())
      .then(data => {
        setDetectingDups(false);
        if (data.success) {
          setDupStatus({
            success: true,
            message: data.message,
            url: data.url
          });
        } else {
          setDupStatus({
            success: false,
            message: (data.error || 'Failed to detect duplicates in JobBank.') + (data.details ? ` (${data.details})` : ''),
            url: data.url
          });
        }
      })
      .catch(err => {
        setDetectingDups(false);
        setDupStatus({ success: false, message: 'Network error occurred while detecting duplicates.' });
        console.error('Error detecting duplicates:', err);
      });
  };

  return (
    <div className="app-container fade-in">
      <div className="glass-panel main-form" style={{ maxWidth: '900px' }}>
        <header style={{ textAlign: 'center', marginBottom: '2rem' }}>
          <div style={{ display: 'inline-flex', alignItems: 'center', justifyContent: 'center', background: 'rgba(58, 123, 213, 0.1)', padding: '12px', borderRadius: '50%', marginBottom: '10px' }}>
            <FaShieldAlt style={{ fontSize: '2.5rem', color: 'var(--primary-color)' }} />
          </div>
          <h1 style={{ fontSize: '2rem', color: 'var(--text-dark)', marginBottom: '0.5rem' }}>System Administration</h1>
          <p className="subtitle">GoodJobNet Admin Portal</p>
        </header>

        {/* User Session Info Card */}
        <div style={{ background: 'rgba(255, 255, 255, 0.6)', border: '1px solid var(--glass-border)', borderRadius: '12px', padding: '1.5rem', marginBottom: '2rem' }}>
          <h2 style={{ fontSize: '1.2rem', color: 'var(--text-dark)', marginBottom: '1rem', display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
            <FaUser style={{ color: 'var(--primary-color)' }} /> Active Session Info
          </h2>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: '1rem' }}>
            <div>
              <strong style={{ color: 'var(--text-light)', fontSize: '0.85rem' }}>Account Name</strong>
              <p style={{ fontWeight: '600' }}>{user?.name || 'N/A'}</p>
            </div>
            <div>
              <strong style={{ color: 'var(--text-light)', fontSize: '0.85rem' }}>System Role</strong>
              <p style={{ fontWeight: '600', color: user?.role === 'admin' ? '#27ae60' : 'var(--text-dark)' }}>
                {user?.role === 'admin' ? 'Administrator' : user?.role || 'Standard User'}
              </p>
            </div>
          </div>
        </div>

        {/* Admin Tools Navigation Grid (Icons) */}
        <h2 style={{ fontSize: '1.2rem', color: 'var(--text-dark)', marginBottom: '1rem' }}>Admin Tools & Actions</h2>
        <div className="nav-grid mb-2">
          {/* Card 1: Review New Job Opportunities */}
          <a
            href={stats.new_jobs_url || '#'}
            target="_blank"
            rel="noopener noreferrer"
            className="nav-card"
            style={{ opacity: stats.new_jobs_url && stats.new_jobs_url !== '#' ? 1 : 0.6 }}
          >
            <FaBriefcase />
            <h3>Review New Job Opportunities</h3>
          </a>

          {/* Card 2: Review New Job Seekers */}
          {stats.new_seekers_url && stats.new_seekers_url !== '#' ? (
            <a
              href={stats.new_seekers_url}
              target="_blank"
              rel="noopener noreferrer"
              className="nav-card"
            >
              <FaUserTie />
              <h3>Review New Job Seekers</h3>
            </a>
          ) : (
            <div className="nav-card" style={{ opacity: 0.6, cursor: 'not-allowed' }}>
              <FaUserTie />
              <h3>Review New Job Seekers</h3>
            </div>
          )}

          {/* Card 3: Update jobBank jobSeeker information */}
          <button
            type="button"
            onClick={() => setPendingAction('updateJobSeekerInfo')}
            disabled={updating}
            className="nav-card"
            style={{ opacity: updating ? 0.7 : 1 }}
          >
            <FaSync className={updating ? 'spin' : ''} />
            <h3>{updating ? 'Updating jobSeeker info...' : 'Update JobBank & Phone Verification jobSeeker information'}</h3>
          </button>

          {/* Card 4: Export Jobs from JSearch */}
          <button
            type="button"
            onClick={() => setPendingAction('exportJSearchJobs')}
            disabled={exporting}
            className="nav-card"
            style={{ opacity: exporting ? 0.7 : 1 }}
          >
            <FaCloudDownloadAlt className={exporting ? 'spin' : ''} />
            <h3>{exporting ? 'Exporting Jobs (JSearch & Companies)...' : 'Export Jobs (JSearch & Featured Companies)'}</h3>
          </button>

          {/* Card 5: Import JobSeeker CSV from Computer */}
          <input
            ref={csvFileInputRef}
            type="file"
            accept=".csv,text/csv"
            style={{ display: 'none' }}
            onChange={handleCsvFileSelected}
          />
          <button
            type="button"
            onClick={() => setPendingAction('syncJobSeekersCsv')}
            disabled={syncingCsv}
            className="nav-card"
            style={{ opacity: syncingCsv ? 0.7 : 1 }}
          >
            <FaSync className={syncingCsv ? 'spin' : ''} />
            <h3>{syncingCsv ? 'Importing JobSeeker CSV...' : 'Import JobSeeker CSV to Google Drive'}</h3>
          </button>

          {/* Card 6: Update HotJobsMapFile */}
          <button
            type="button"
            onClick={handleUpdateHotJobsMap}
            disabled={updatingMap}
            className="nav-card"
            style={{ opacity: updatingMap ? 0.7 : 1 }}
          >
            <FaMapMarkedAlt className={updatingMap ? 'spin' : ''} />
            <h3>{updatingMap ? 'Updating HotJobsMapFile...' : 'Update HotJobsMapFile'}</h3>
          </button>

          {/* Card 7: Detect JobBank Address Duplicates */}
          <button
            type="button"
            onClick={handleDetectJobBankDuplicates}
            disabled={detectingDups}
            className="nav-card"
            style={{ opacity: detectingDups ? 0.7 : 1 }}
          >
            <FaClone className={detectingDups ? 'spin' : ''} />
            <h3>{detectingDups ? 'Scanning JobBank for duplicates...' : 'Detect JobBank Address Duplicates'}</h3>
          </button>

          {/* Card 8: Extract & Stage Jobs from Coach Emails */}
          <button
            type="button"
            onClick={() => setPendingAction('extractEmailJobs')}
            disabled={extractingEmails}
            className="nav-card"
            style={{ opacity: extractingEmails ? 0.7 : 1 }}
          >
            <FaEnvelopeOpenText className={extractingEmails ? 'spin' : ''} />
            <h3>{extractingEmails ? 'Extracting Coach Email Jobs...' : 'Extract Jobs from Coach Emails (Staging Review)'}</h3>
          </button>
        </div>

        {/* Operation Status Feedback */}
        {(updateStatus || exportStatus || syncCsvStatus || mapStatus || dupStatus || emailExtractStatus) && (
          <div style={{ marginTop: '1rem', marginBottom: '1.5rem', textAlign: 'center' }}>
            <p style={{
              fontSize: '1rem',
              fontWeight: 500,
              color: (updateStatus?.success || syncCsvStatus?.success || mapStatus?.success || dupStatus?.success || emailExtractStatus?.success || (exportStatus?.success && !exportStatus?.jsearch_limit_exceeded)) ? 'var(--success)' : 'var(--error)',
              margin: 0
            }}>
              {updateStatus ? updateStatus.message : exportStatus ? exportStatus.message : syncCsvStatus ? syncCsvStatus.message : mapStatus ? mapStatus.message : dupStatus ? dupStatus.message : emailExtractStatus.message}
            </p>
            {exportStatus?.warning && (
              <p style={{ fontSize: '0.9rem', color: '#e67e22', fontWeight: 600, marginTop: '0.5rem' }}>
                ⚠️ {exportStatus.warning}
              </p>
            )}
            {exportStatus?.url && (
              <div style={{ marginTop: '0.75rem' }}>
                <a
                  href={exportStatus.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="btn secondary-btn"
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: '0.5rem',
                    width: 'auto',
                    padding: '0.5rem 1.25rem',
                    fontSize: '0.85rem',
                    background: 'rgba(255,255,255,0.8)',
                    borderColor: 'var(--primary-color)',
                    color: 'var(--primary-color)'
                  }}
                >
                  Open Job Postings Sheet <FaExternalLinkAlt style={{ fontSize: '0.75rem' }} />
                </a>
              </div>
            )}
            {syncCsvStatus?.url && (
              <div style={{ marginTop: '0.75rem' }}>
                <a
                  href={syncCsvStatus.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="btn secondary-btn"
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: '0.5rem',
                    width: 'auto',
                    padding: '0.5rem 1.25rem',
                    fontSize: '0.85rem',
                    background: 'rgba(255,255,255,0.8)',
                    borderColor: 'var(--primary-color)',
                    color: 'var(--primary-color)'
                  }}
                >
                  Open JobSeeker List Google Drive Sheet <FaExternalLinkAlt style={{ fontSize: '0.75rem' }} />
                </a>
              </div>
            )}
            {mapStatus?.url && (
              <div style={{ marginTop: '0.75rem' }}>
                <a
                  href={mapStatus.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="btn secondary-btn"
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: '0.5rem',
                    width: 'auto',
                    padding: '0.5rem 1.25rem',
                    fontSize: '0.85rem',
                    background: 'rgba(255,255,255,0.8)',
                    borderColor: 'var(--primary-color)',
                    color: 'var(--primary-color)'
                  }}
                >
                  Open HotJobsMapFile Spreadsheet <FaExternalLinkAlt style={{ fontSize: '0.75rem' }} />
                </a>
              </div>
            )}
            {dupStatus?.url && (
              <div style={{ marginTop: '0.75rem' }}>
                <a
                  href={dupStatus.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="btn secondary-btn"
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: '0.5rem',
                    width: 'auto',
                    padding: '0.5rem 1.25rem',
                    fontSize: '0.85rem',
                    background: 'rgba(255,255,255,0.8)',
                    borderColor: 'var(--primary-color)',
                    color: 'var(--primary-color)'
                  }}
                >
                  Open JobBank Spreadsheet <FaExternalLinkAlt style={{ fontSize: '0.75rem' }} />
                </a>
              </div>
            )}
            {emailExtractStatus?.url && (
              <div style={{ marginTop: '0.75rem' }}>
                <a
                  href={emailExtractStatus.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="btn secondary-btn"
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: '0.5rem',
                    width: 'auto',
                    padding: '0.5rem 1.25rem',
                    fontSize: '0.85rem',
                    background: 'rgba(255,255,255,0.8)',
                    borderColor: 'var(--primary-color)',
                    color: 'var(--primary-color)'
                  }}
                >
                  Open email_job_extraction Spreadsheet <FaExternalLinkAlt style={{ fontSize: '0.75rem' }} />
                </a>
              </div>
            )}
            {emailExtractStatus?.rows && emailExtractStatus.rows.length > 0 && (
              <div className="table-container" style={{ marginTop: '1.25rem', textAlign: 'left', maxHeight: '380px', overflowY: 'auto' }}>
                <table>
                  <thead>
                    <tr>
                      <th>Company</th>
                      <th>City</th>
                      <th>Zip</th>
                      <th>Available Jobs</th>
                      <th>Special Considerations</th>
                      <th>Career Page</th>
                      <th>Action Needed</th>
                    </tr>
                  </thead>
                  <tbody>
                    {emailExtractStatus.rows.map((r, idx) => (
                      <tr key={idx}>
                        <td style={{ fontWeight: '600' }}>{r.Name}</td>
                        <td>{r.City || '—'}</td>
                        <td>{r.Zip || '—'}</td>
                        <td>{r['Available Jobs']}</td>
                        <td>{r['Special Considerations'] || '—'}</td>
                        <td>
                          {r['Career Page'] ? (
                            <a href={r['Career Page']} target="_blank" rel="noopener noreferrer" style={{ color: 'var(--primary-color)' }}>
                              Link
                            </a>
                          ) : '—'}
                        </td>
                        <td style={{ color: r['Requries Action'] ? '#c0392b' : '#27ae60', fontWeight: 500 }}>
                          {r['Requries Action'] || 'Ready'}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}

        {/* Actions Footer */}
        <div className="actions mt-2 text-center" style={{ display: 'flex', justifyContent: 'center', gap: '1rem' }}>
          <button
            type="button"
            className="btn secondary-btn"
            style={{ maxWidth: '350px' }}
            onClick={() => navigate('/employment-dashboard')}
          >
            Back to Employment Center Dashboard
          </button>
        </div>
        {/* Action Summary Confirmation Modal */}
        {pendingAction && ADMIN_ACTION_SUMMARIES[pendingAction] && (() => {
          const info = ADMIN_ACTION_SUMMARIES[pendingAction];
          const handleConfirm = () => {
            const action = pendingAction;
            setPendingAction(null);
            if (action === 'updateJobSeekerInfo') handleUpdateJobSeekerInfo();
            else if (action === 'exportJSearchJobs') handleExportJSearchJobs();
            else if (action === 'syncJobSeekersCsv') handleSyncJobSeekersCsv();
            else if (action === 'extractEmailJobs') handleExtractEmailJobs();
          };
          return (
            <div className="admin-modal-overlay" onClick={() => setPendingAction(null)}>
              <div
                className="admin-modal-card"
                role="dialog"
                aria-modal="true"
                aria-labelledby="admin-modal-title"
                onClick={(e) => e.stopPropagation()}
              >
                <div className="admin-modal-header">
                  <h3 id="admin-modal-title">{info.title}</h3>
                  <button
                    type="button"
                    className="admin-modal-close"
                    aria-label="Close popup"
                    onClick={() => setPendingAction(null)}
                  >
                    <FaTimes />
                  </button>
                </div>

                <div className="admin-modal-section">
                  <h4>What This Feature Does</h4>
                  <p>{info.summary}</p>
                </div>

                <div className="admin-modal-section">
                  <h4>Input Files</h4>
                  <ul className="admin-modal-file-list">
                    {info.inputs.map((item, idx) => (
                      <li key={idx}>
                        <strong>{item.name}</strong>
                        <span className="admin-modal-file-loc">{item.location}</span>
                      </li>
                    ))}
                  </ul>
                </div>

                <div className="admin-modal-section">
                  <h4>Output Files</h4>
                  <ul className="admin-modal-file-list">
                    {info.outputs.map((item, idx) => (
                      <li key={idx}>
                        <strong>{item.name}</strong>
                        <span className="admin-modal-file-loc">{item.location}</span>
                      </li>
                    ))}
                  </ul>
                </div>

                <div className="admin-modal-actions">
                  <button
                    type="button"
                    className="btn secondary-btn"
                    style={{ width: 'auto' }}
                    onClick={() => setPendingAction(null)}
                  >
                    Cancel
                  </button>
                  <button
                    type="button"
                    className="btn primary-btn"
                    style={{ width: 'auto' }}
                    onClick={handleConfirm}
                  >
                    {info.confirmLabel}
                  </button>
                </div>
              </div>
            </div>
          );
        })()}
      </div>
    </div>
  );
}

export default AdminPage;
