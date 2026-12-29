import { useQuery } from '@tanstack/react-query'
import { Link, useNavigate } from '@tanstack/react-router'
import {
  type AdminUserResponse,
  type AdminUserUpdate,
  resetUserQuota,
  updateUser,
} from 'api-client'
import { useState } from 'react'
import { ask, messageOf } from '@/api'
import { localDay } from '@/admin/format'
import { Loaded, PageHead, Pages, TableFrame, Tag } from '@/admin/parts'
import { peopleQuery, useAdminChange } from '@/admin/queries'
import { personName } from '@/admin/usage'
import { SearchBox } from '@/library/SearchBox'
import { meQuery } from '@/queries'
import { usersRoute } from '@/router'
import { Button } from '@/ui/Button'
import { Dialog, DialogButtons } from '@/ui/Dialog'
import { Problem } from '@/ui/Field'

const nameOf = ({ id, ...user }: AdminUserResponse) => personName({ user_id: id, ...user })

export function UsersPage() {
  const { q = '', page = 1 } = usersRoute.useSearch()
  const navigate = useNavigate()
  const people = useQuery(peopleQuery(q, page))
  const total = people.data?.total

  return (
    <>
      <PageHead
        title="Users"
        about="You set the tier by hand, because there are no payments yet. The credits of a new tier start at the next reset, at 00:00 UTC."
        {...(total !== undefined && { count: total === 1 ? '1 account' : `${total} accounts` })}
      />
      <div className="flex max-w-xl">
        <SearchBox
          q={q}
          label="Search names and email addresses"
          placeholder="Search names and email addresses"
          onSearch={(q, options) =>
            void navigate({ to: '/admin/users', search: q ? { q } : {}, ...options })
          }
        />
      </div>
      <Loaded query={people}>
        {({ users, total }) => (
          <>
            {users.length === 0 ? (
              <p>{q ? `Nobody matches “${q}”.` : 'Nobody here.'}</p>
            ) : (
              <TableFrame name="Users">
                <thead>
                  <tr className="border-b border-ink">
                    {['Account', 'Tier', 'Role', 'Joined', 'Credits of today'].map((name) => (
                      <th
                        key={name}
                        scope="col"
                        className="px-4 py-2.5 font-semibold whitespace-nowrap"
                      >
                        {name}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {users.map((user) => (
                    <Person key={user.id} user={user} />
                  ))}
                </tbody>
              </TableFrame>
            )}
            <Pages page={page} total={total} newer="Newer accounts" older="Older accounts" />
          </>
        )}
      </Loaded>
    </>
  )
}

function Person({ user }: { user: AdminUserResponse }) {
  const isMe = useQuery(meQuery).data?.id === user.id
  const [isAsking, setIsAsking] = useState(false)
  const change = useAdminChange((body: AdminUserUpdate) =>
    ask(updateUser({ path: { user_id: user.id }, body })),
  )
  const restore = useAdminChange(() => ask(resetUserQuota({ path: { user_id: user.id } })))
  const problem = change.error ?? restore.error
  const name = nameOf(user)

  return (
    <tr className="border-b border-rule last:border-0">
      <th scope="row" className="min-w-56 px-4 py-2 font-normal">
        <Link
          to="/admin/dashboard/people/$userId"
          params={{ userId: user.id }}
          className="font-medium wrap-anywhere underline-offset-3 hover:underline"
        >
          {name}
        </Link>{' '}
        {isMe && <Tag>You</Tag>}
        <span className="block wrap-anywhere text-soft">{user.email ?? user.id}</span>
        {problem && <Problem>{messageOf(problem)}</Problem>}
      </th>
      <td className="px-4 py-2">
        <select
          aria-label={`Tier of ${name}`}
          value={user.tier}
          onChange={({ target }) =>
            change.mutate({ tier: target.value === 'paid' ? 'paid' : 'free' })
          }
          className="h-11 border-b border-soft bg-stock pr-2"
        >
          <option value="free">Free</option>
          <option value="paid">Paid</option>
        </select>
      </td>
      <td className="px-4 py-2 whitespace-nowrap">
        {user.role === 'admin' ? 'Admin' : 'User'}{' '}
        {!isMe && (
          <Button
            look="link"
            className="ml-2"
            aria-label={`Change the role of ${name}`}
            onClick={() => setIsAsking(true)}
          >
            Change
          </Button>
        )}
        {isAsking && <RoleDialog user={user} onClose={() => setIsAsking(false)} />}
      </td>
      <td className="px-4 py-2 whitespace-nowrap">
        {user.created_at && localDay(user.created_at)}
      </td>
      <td className="px-4 py-2">
        <div className="flex items-center gap-3 whitespace-nowrap">
          <Button
            look="link"
            aria-label={`Give back today’s credits of ${name}`}
            disabled={restore.isPending}
            onClick={() => restore.mutate(undefined)}
          >
            Give back
          </Button>
          <span role="status">{restore.isSuccess && 'Done'}</span>
        </div>
      </td>
    </tr>
  )
}

/** An admin can do everything here, so it takes two clicks. */
function RoleDialog({ user, onClose }: { user: AdminUserResponse; onClose: () => void }) {
  const isAdmin = user.role === 'admin'
  const change = useAdminChange(
    () =>
      ask(
        updateUser({
          path: { user_id: user.id },
          body: { role: isAdmin ? 'user' : 'admin' },
        }),
      ),
    onClose,
  )
  return (
    <Dialog
      title={
        isAdmin ? `Take admin rights from ${nameOf(user)}?` : `Make ${nameOf(user)} an admin?`
      }
      onClose={onClose}
    >
      <p className="whitespace-normal">
        {isAdmin
          ? 'They keep their account and papers, but can’t open these pages any more.'
          : 'They can then change models, budgets, settings and everyone’s account, and make others an admin.'}
      </p>
      {user.email && <p className="font-mono wrap-anywhere whitespace-normal">{user.email}</p>}
      {change.isError && <Problem>{messageOf(change.error)}</Problem>}
      <DialogButtons>
        <Button look="quiet" onClick={onClose}>
          Cancel
        </Button>
        <Button
          look="solid"
          disabled={change.isPending}
          onClick={() => change.mutate(undefined)}
        >
          {isAdmin ? 'Take admin rights' : 'Make admin'}
        </Button>
      </DialogButtons>
    </Dialog>
  )
}
