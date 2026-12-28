import type { Invitation } from '../api/organizations'

export function InvitationDelivery({ invitation }: { invitation: Invitation }) {
  if (invitation.delivery_status === 'failed') {
    return (
      <p className='admin-panel-error' role='alert'>
        {`The invitation for ${invitation.email} was saved, but the email could not be sent. Check the email settings and resend it.`}
      </p>
    )
  }
  if (invitation.delivery_status === 'captured') {
    return (
      <div role='status'>
        <p className='admin-panel-success'>{`Invitation for ${invitation.email} captured for local development.`}</p>
        {invitation.dev_invitation_link && (
          <p className='admin-dev-link'>
            Local development link: <a href={invitation.dev_invitation_link}>{invitation.dev_invitation_link}</a>
          </p>
        )}
      </div>
    )
  }
  return (
    <p className='admin-panel-success' role='status'>
      {`Invitation sent to ${invitation.email}.`}
    </p>
  )
}
